import frappe
from frappe import _
from frappe.query_builder.functions import Count, Sum
from frappe.utils.data import cint, flt

from commera.core import latest_committed_reads

# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
from commera.discounts import records
from commera.discounts.allocations import get_allocations
from commera.discounts.cart_context import get_cart_context

# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
from commera.discounts.codes import get_coupon
from commera.plugin_events import fire_event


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


# //// Neoffice — added: a sale billed straight at the desk is a use too.
def record_uses_on_invoice(invoice, method=None):
	# One that continues an order was counted there.
	# //// Neoffice — a till sale counts too: one priced without the shop's discounts has no allocation and counts nothing.
	if invoice.is_return:
		return
	if not any(item.get("sales_order") or item.get("delivery_note") for item in invoice.items):
		record_discount_uses(invoice)


# //// Neoffice — added: an order typed at the desk is a draft in the making; its uses count when it is confirmed.
def record_uses_on_placement(sales_order, method=None):
	if sales_order.order_type == "Shopping Cart" or any(
		item.get("prevdoc_docname") for item in sales_order.items
	):
		record_discount_uses(sales_order)


def record_uses_on_submit(sales_order, method=None):
	if not frappe.db.exists("Commera Discount Use", {"sales_order": sales_order.name}):
		record_discount_uses(sales_order)


def check_discount_capacity(sales_order, *, for_update: bool):
	"""Check current limits before opening a payment and again at order insertion."""
	amounts = {}
	for allocation in get_allocations(sales_order):
		key = (allocation["discount"], allocation.get("code"))
		amounts[key] = amounts.get(key, 0) + flt(allocation["amount"])
	if not amounts:
		return {}, {}, []

	# An amended order is the same placement as the order it replaces, so it keeps that order's uses.
	earlier_orders = get_earlier_orders(sales_order) if sales_order.amended_from else []
	conversion_rate = flt(sales_order.conversion_rate) or 1
	base_amounts = {}
	for (discount, _code), amount in amounts.items():
		base_amounts[discount] = base_amounts.get(discount, 0) + flt(amount * conversion_rate, 2)
	validate_discount_limits(sales_order, amounts, base_amounts, earlier_orders, for_update=for_update)
	return amounts, base_amounts, earlier_orders


def record_discount_uses(sales_order, method=None):
	# A use counts once; billing or returning it never changes it.
	# //// Neoffice — a cancel or a deletion gives it back (release_discount_uses); the document is an order or a desk invoice.
	link = "sales_invoice" if sales_order.doctype == "Sales Invoice" else "sales_order"
	amounts, base_amounts, earlier_orders = check_discount_capacity(sales_order, for_update=True)
	if not amounts:
		return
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


# //// Neoffice — added: a cancelled or deleted order gives its uses back, as ERPNext gives back its coupon's.
@latest_committed_reads()
def release_discount_uses(document, method=None):
	use = frappe.qb.DocType("Commera Discount Use")
	column = use.sales_invoice if document.doctype == "Sales Invoice" else use.sales_order
	# A locking read: two cancellations of one order give a use back once.
	rows = (
		frappe.qb.from_(use)
		.select(use.name, use.discount, use.code, use.base_amount, use.base_order_total)
		.where(column == document.name)
		.for_update()
		.run(as_dict=True)
	)
	if not rows:
		return
	rule = frappe.qb.DocType("Pricing Rule")
	for name in {row.discount for row in rows}:
		own = [row for row in rows if row.discount == name]
		(
			frappe.qb.update(rule)
			.set(rule.custom_shop_times_used, rule.custom_shop_times_used - 1)
			.set(
				rule.custom_shop_discount_given,
				rule.custom_shop_discount_given - sum(flt(row.base_amount) for row in own),
			)
			.set(rule.custom_shop_sales, rule.custom_shop_sales - flt(own[0].base_order_total))
			.where((rule.name == name) & (rule.custom_shop_times_used > 0))
		).run()
		frappe.clear_document_cache("Pricing Rule", name)
	coupon = frappe.qb.DocType("Coupon Code")
	for code in {row.code for row in rows if row.code}:
		# The counter ERPNext itself counts on, and like it never below zero.
		(
			frappe.qb.update(coupon)
			.set(coupon.used, coupon.used - 1)
			.where((coupon.coupon_code == code) & (coupon.used > 0))
		).run()
	frappe.db.delete("Commera Discount Use", {"name": ("in", [row.name for row in rows])})


# //// Neoffice — added: a till sale that is returned in full gives its uses back, as its cancellation does. A part of it
# //// returned leaves them: the customer kept the rest, and with it the discount.
def release_uses_on_full_return(invoice, method=None):
	if not (invoice.get("is_return") and invoice.get("return_against")):
		return
	original = frappe.db.get_value(
		"Sales Invoice", invoice.return_against, ["name", "is_pos", "docstatus"], as_dict=True
	)
	if (
		not original
		or not original.is_pos
		or original.docstatus != 1
		or not is_returned_in_full(original.name)
	):
		return
	release_discount_uses(frappe._dict(doctype="Sales Invoice", name=original.name))


def is_returned_in_full(invoice: str) -> bool:
	sold = {}
	for row in frappe.get_all("Sales Invoice Item", filters={"parent": invoice}, fields=["item_code", "qty"]):
		sold[row.item_code] = sold.get(row.item_code, 0) + flt(row.qty)
	returns = frappe.get_all(
		"Sales Invoice", filters={"return_against": invoice, "is_return": 1, "docstatus": 1}, pluck="name"
	)
	returned = {}
	for row in frappe.get_all(
		"Sales Invoice Item", filters={"parent": ["in", returns or [""]]}, fields=["item_code", "qty"]
	):
		returned[row.item_code] = returned.get(row.item_code, 0) + abs(flt(row.qty))
	return bool(sold) and all(flt(returned.get(item_code)) >= qty for item_code, qty in sold.items())


@latest_committed_reads()
def validate_discount_limits(
	sales_order, amounts: dict, base_amounts: dict, earlier_orders: list[str], *, for_update: bool = True
):
	# A locking read waits for a concurrent placement and sees its commit; a plain read would not (REPEATABLE READ).
	cart = get_cart_context(sales_order)
	labels = {discount: code for discount, code in amounts}
	for discount_name in sorted(base_amounts):
		counters = frappe.db.get_value(
			# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
			"Pricing Rule",
			discount_name,
			["custom_shop_times_used", "custom_shop_discount_given"],
			as_dict=True,
			for_update=for_update,
		)
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		discount = records.get(discount_name)
		label = labels[discount_name] or discount.title
		earlier_uses, earlier_amount = get_earlier_usage({"discount": discount_name}, earlier_orders)
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		uses = cint(counters.custom_shop_times_used) - earlier_uses
		if discount.usage_limit and uses >= cint(discount.usage_limit):
			frappe.throw(_("{0} has been used up by other orders.").format(label), DiscountLimitError)
		if flt(discount.budget):
			budget = flt(discount.budget) * discount.get_company_exchange_rate()
			# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
			given = flt(counters.custom_shop_discount_given) - earlier_amount + base_amounts[discount_name]
			if flt(given, 2) > flt(budget, 2):
				frappe.throw(_("{0} has run out of budget.").format(label), DiscountLimitError)
		if discount.once_per_customer and has_used_before(
			discount_name, cart, earlier_orders, for_update=for_update
		):
			frappe.throw(
				_("This customer has already used {0} on another order.").format(label), DiscountLimitError
			)

	for code in sorted(code for _discount, code in amounts if code):
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		coupon = get_coupon(code, for_update=for_update)
		# The till counts on the same coupon, so its uses bind the shop too.
		uses = cint(coupon.used) - get_earlier_usage({"code": code}, earlier_orders)[0]
		if coupon.custom_shop_generated and uses > 0:
			frappe.throw(
				_("{0} is a single-use code and another order has used it.").format(code), DiscountLimitError
			)
		# //// Neoffice — uses and spend are counted on ERPNext's rule and coupon.
		if cint(coupon.maximum_use) and uses >= cint(coupon.maximum_use):
			frappe.throw(_("{0} has been used up by other orders.").format(code), DiscountLimitError)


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
