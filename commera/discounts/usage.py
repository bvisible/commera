import frappe
from frappe import _
from frappe.query_builder.functions import Count, Sum
from frappe.utils import escape_html
from frappe.utils.data import cint, flt

# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
from commera.discounts import neo_usage
from commera.discounts.allocations import get_allocations
from commera.discounts.cart_context import get_cart_context
from commera.events.outbox import fire_event
from commera.platform.db import latest_committed_reads


class DiscountLimitError(frappe.ValidationError):
	pass


def has_used_before(
	discount: str, cart, excluded_orders: list[str] | None = None, for_update: bool = False
) -> bool:
	use = frappe.qb.DocType("Commera Discount Use")
	identity = None
	for field, value in (("customer", cart.customer), ("email", cart.email), ("phone", cart.phone)):
		if value:
			identity = (use[field] == value) if identity is None else identity | (use[field] == value)
	if identity is None:
		return False
	query = frappe.qb.from_(use).select(use.name).where((use.discount == discount) & identity).limit(1)
	if excluded_orders:
		# //// Neoffice — a use is on an order or on an invoice
		for column in (use.sales_order, use.sales_invoice):
			query = query.where(column.isnull() | column.notin(excluded_orders))
	if for_update:
		query = query.for_update()
	return bool(query.run())


def is_first_order(cart) -> bool:
	# Draft orders count: cash on delivery stays draft.
	sales_order = frappe.qb.DocType("Sales Order")
	identity = None
	if cart.customer:
		identity = sales_order.customer == cart.customer
	if cart.email:
		by_email = sales_order.contact_email == cart.email
		identity = by_email if identity is None else identity | by_email
	if identity is None:
		return True
	query = (
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where(identity & (sales_order.docstatus < 2) & (sales_order.order_type == "Shopping Cart"))
		.limit(1)
	)
	if cart.doc.doctype == "Sales Order" and cart.doc.name:
		query = query.where(sales_order.name != cart.doc.name)
	if query.run():
		return False
	# //// Neoffice — a sale already billed to the customer, at the till or at the desk, is an order too: without it the
	# //// till would give a first-order discount to a customer who has bought there every week.
	if not cart.customer:
		return True
	invoice = frappe.qb.DocType("Sales Invoice")
	billed = (
		frappe.qb.from_(invoice)
		.select(invoice.name)
		.where((invoice.customer == cart.customer) & (invoice.docstatus == 1) & (invoice.is_return == 0))
		.limit(1)
	)
	return not billed.run()


# //// Neoffice — an amended order or invoice
def get_earlier_orders(doc) -> list[str]:
	orders = []
	name = doc.amended_from
	while name:
		orders.append(name)
		# //// Neoffice — order or invoice
		name = frappe.db.get_value(doc.doctype, name, "amended_from")
	return orders


def check_discount_capacity(sales_order, *, for_update: bool, strict: bool = True):
	"""Check current limits before opening a payment and again at order insertion.
	When not strict, a reached limit comes back as a message instead of an error."""
	amounts = {}
	for allocation in get_allocations(sales_order):
		key = (allocation["discount"], allocation.get("code"))
		amounts[key] = amounts.get(key, 0) + flt(allocation["amount"])
	if not amounts:
		return {}, {}, [], []

	# An amended order is the same placement as the order it replaces, so it keeps that order's uses.
	earlier_orders = get_earlier_orders(sales_order) if sales_order.amended_from else []
	conversion_rate = flt(sales_order.conversion_rate) or 1
	base_amounts = {}
	for (discount, _code), amount in amounts.items():
		base_amounts[discount] = base_amounts.get(discount, 0) + flt(amount * conversion_rate, 2)
	breaches = validate_discount_limits(
		sales_order, amounts, base_amounts, earlier_orders, for_update=for_update, strict=strict
	)
	return amounts, base_amounts, earlier_orders, breaches


def record_discount_uses(sales_order, method=None):
	# //// Neoffice — the document is an order or a desk invoice; a cancel or a deletion gives its use back
	# //// (neo_usage.release_discount_uses).
	link = "sales_invoice" if sales_order.doctype == "Sales Invoice" else "sales_order"
	# A captured payment cannot be refused here: the shopper has paid, so the order keeps its discount.
	paid = bool(sales_order.flags.get("commera_paid_capture"))
	amounts, base_amounts, earlier_orders, breaches = check_discount_capacity(
		sales_order, for_update=True, strict=not paid
	)
	if not amounts:
		return
	note_exceeded_limits(sales_order, breaches)
	conversion_rate = flt(sales_order.conversion_rate) or 1
	# //// Neoffice — order or invoice
	if earlier_orders and frappe.db.exists("Commera Discount Use", {link: ["in", earlier_orders]}):
		return

	for (discount, code), amount in amounts.items():
		frappe.get_doc(
			{
				"doctype": "Commera Discount Use",
				"discount": discount,
				"code": code,
				# //// Neoffice — order or invoice
				link: sales_order.name,
				"amount": amount,
				"order_total": flt(sales_order.grand_total),
				"base_amount": flt(amount * conversion_rate, 2),
				"base_order_total": flt(sales_order.base_grand_total),
				"customer": sales_order.customer,
				"email": (sales_order.contact_email or "").lower() or None,
				# //// Neoffice — an invoice has no contact_phone
				"phone": sales_order.get("contact_mobile") or sales_order.get("contact_phone") or None,
			}
		).insert(ignore_permissions=True)
	add_usage(base_amounts, {code for _discount, code in amounts if code}, flt(sales_order.base_grand_total))
	for (discount, code), amount in amounts.items():
		# //// Neoffice — the event names the order or the invoice
		fire_event(
			"discount_used",
			sales_order.doctype,
			sales_order.name,
			data={"discount": discount, "code": code, "amount": amount},
			key=f"{discount}-{code or ''}",
		)


def note_exceeded_limits(sales_order, breaches: list[str]):
	if not breaches:
		return
	note = _("The payment was already captured, so this order keeps its discount past the limit: {0}")
	# //// Neoffice — once each: the shop's limit and the ERP's own coupon refuse the same code in the same words.
	sales_order.add_comment("Comment", escape_html(note.format(" ".join(dict.fromkeys(breaches)))))


@latest_committed_reads()
def validate_discount_limits(
	sales_order,
	amounts: dict,
	base_amounts: dict,
	earlier_orders: list[str],
	*,
	for_update: bool = True,
	strict: bool = True,
) -> list[str]:
	# A locking read waits for a concurrent placement and sees its commit; a plain read would not (REPEATABLE READ).
	breaches = []

	def breach(message: str):
		if strict:
			frappe.throw(message, DiscountLimitError)
		breaches.append(message)

	cart = get_cart_context(sales_order)
	labels = {discount: code for discount, code in amounts}
	for discount_name in sorted(base_amounts):
		counters = frappe.db.get_value(
			# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
			"Pricing Rule",
			discount_name,
			["custom_shop_times_used as times_used", "custom_shop_discount_given as discount_given"],
			as_dict=True,
			for_update=for_update,
		)
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		discount = neo_usage.get_counted_discount(discount_name)
		label = labels[discount_name] or discount.title
		earlier_uses, earlier_amount = get_earlier_usage({"discount": discount_name}, earlier_orders)
		if discount.usage_limit and cint(counters.times_used) - earlier_uses >= cint(discount.usage_limit):
			breach(_("{0} has been used up by other orders.").format(label))
		if flt(discount.budget):
			budget = flt(discount.budget) * discount.get_company_exchange_rate()
			given = flt(counters.discount_given) - earlier_amount + base_amounts[discount_name]
			if flt(given, 2) > flt(budget, 2):
				breach(_("{0} has run out of budget.").format(label))
		if discount.once_per_customer and has_used_before(
			discount_name, cart, earlier_orders, for_update=for_update
		):
			breach(_("This customer has already used {0} on another order.").format(label))

	for code in sorted(code for _discount, code in amounts if code):
		# //// Neoffice — a code is an ERPNext coupon: the till counts on it too, and it may have a limit of its own.
		if message := neo_usage.get_code_breach(code, earlier_orders, for_update=for_update):
			breach(message)
	return breaches


def get_earlier_usage(filters: dict, earlier_orders: list[str]) -> tuple[int, float]:
	if not earlier_orders:
		return 0, 0.0
	use = frappe.qb.DocType("Commera Discount Use")
	query = (
		frappe.qb.from_(use)
		.select(Count(use.name), Sum(use.base_amount))
		# //// Neoffice — order or invoice
		.where(use.sales_order.isin(earlier_orders) | use.sales_invoice.isin(earlier_orders))
	)
	for field, value in filters.items():
		query = query.where(use[field] == value)
	count, amount = query.run()[0]
	return cint(count), flt(amount)


@latest_committed_reads()
def add_usage(base_amounts: dict[str, float], codes: set[str], base_order_total: float):
	# Increments, not recounts: the update reads the latest committed counter, whatever this snapshot holds.
	# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
	rule = frappe.qb.DocType("Pricing Rule")
	for name, base_amount in base_amounts.items():
		(
			# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
			frappe.qb.update(rule)
			.set(rule.custom_shop_times_used, rule.custom_shop_times_used + 1)
			.set(rule.custom_shop_discount_given, rule.custom_shop_discount_given + base_amount)
			.set(rule.custom_shop_sales, rule.custom_shop_sales + base_order_total)
			.where(rule.name == name)
		).run()
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		frappe.clear_document_cache("Pricing Rule", name)
	coupon = frappe.qb.DocType("Coupon Code")
	for code in codes:
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		(frappe.qb.update(coupon).set(coupon.used, coupon.used + 1).where(coupon.coupon_code == code)).run()
