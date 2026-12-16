# //// Neoffice — added file (no upstream equivalent). Loyalty points on the shop (commera_loyalty).
"""The shop shows and takes the points ERPNext holds (Loyalty Point Entry), of the customer's Loyalty Program.

On a cart the points are a charge line below zero, marked `commera_cart_charge = "loyalty"`: the tax is
unchanged, as points are a way to pay and not a discount. The order keeps the line and holds the points; its
invoice drops the line and lets ERPNext book the redemption (points_orders.py).
"""

import frappe
from frappe import _
from frappe.utils.data import cint, flt, today

SETTINGS = "Commera Loyalty Settings"
USED = "custom_loyalty_points"
VALUE = "custom_loyalty_amount"
MARKER = "commera_cart_charge"
KIND = "loyalty"
STEP = 10  # the balance is offered by tens, as the old shop did


def get_portal_customer(user: str) -> str | None:
	# Imported late: core loads the plugin registry, which loads the discounts that load this module.
	from commera.core import get_cached_portal_customer

	return get_cached_portal_customer(user)


def is_offered() -> bool:
	return bool(frappe.db.get_single_value(SETTINGS, "enabled", cache=True))


def get_program(customer: str, company: str):
	"""The customer's program, when it is this company's and its points can be booked."""
	name = frappe.db.get_value("Customer", customer, "loyalty_program")
	if not name:
		return None
	program = frappe.get_cached_doc("Loyalty Program", name)
	if program.company and program.company != company:
		return None
	return program if program.expense_account and flt(program.conversion_factor) else None


def get_points(customer: str, program: str, company: str) -> int:
	from erpnext.accounts.doctype.loyalty_program.loyalty_program import get_loyalty_details

	details = get_loyalty_details(customer, program, company=company)
	return max(cint(details.get("loyalty_points")), 0)


def money(amount: float) -> float:
	return flt(amount, cint(frappe.db.get_default("currency_precision")) or 2)


def get_balance(customer: str | None, company: str) -> dict | None:
	"""None when the shop offers no points to this customer."""
	if not customer or not is_offered():
		return None
	program = get_program(customer, company)
	if not program:
		return None
	points = get_points(customer, program.name, company)
	usable = points - points % STEP
	factor = flt(program.conversion_factor)
	return {
		"program": program.name,
		"points": points,
		"usable": usable,
		"factor": factor,
		"value": money(usable * factor),
	}


def get_cart_company() -> str:
	return frappe.get_cached_doc("Commera Settings").get("company") or frappe.defaults.get_global_default(
		"company"
	)


def set_cart_points(cart, amount) -> None:
	"""Points take the place of a code or a gift card on the cart, and the reverse."""
	amount = cint(amount)
	if amount <= 0:
		cart.custom_loyalty_points = 0
		return
	balance = get_balance(get_portal_customer(cart.user), get_cart_company())
	if not balance or not balance["points"]:
		frappe.throw(_("You have no loyalty points to use."))
	if amount > balance["points"]:
		frappe.throw(_("You have {0} loyalty points.").format(balance["points"]))
	cart.custom_loyalty_points = amount - amount % STEP  # a number typed between two tens would not fit cents
	cart.custom_gift_card = None
	cart.discount_codes = None


def get_points_rows(doc) -> list:
	return [row for row in doc.get("taxes") or [] if row.get(MARKER) == KIND]


def get_value_on(doc) -> float:
	"""What the points take off this document, as a positive amount."""
	return money(-sum(flt(row.tax_amount) for row in get_points_rows(doc)))


def as_discount_rows(amount: float) -> list[dict]:
	"""The points' line of a summary, listed with the discounts."""
	return [{"label": _("Loyalty points"), "amount": money(amount)}] if amount > 0 else []


def get_points_discount_rows(doc) -> list[dict]:
	return as_discount_rows(get_value_on(doc))


def drop_rows(doc) -> bool:
	rows = get_points_rows(doc)
	if not rows:
		return False
	doc.set("taxes", [row for row in doc.taxes if row not in rows])
	for index, row in enumerate(doc.taxes, start=1):
		row.idx = index
	return True


def remove_points(doc) -> None:
	"""Before each new pricing of a cart: the points are taken again at its end."""
	if doc.docstatus != 0 or doc.doctype != "Quotation":
		return
	if drop_rows(doc):
		doc.calculate_taxes_and_totals()
	doc.set(VALUE, 0)


def apply_points(doc) -> bool:
	"""Called at the end of the cart's pricing (discounts/pricing.py), for the saved cart and its preview."""
	if doc.doctype != "Quotation" or cint(doc.get(USED)) <= 0 or doc.get("quotation_to") != "Customer":
		return False
	wanted = cint(doc.get(USED))
	doc.set(USED, 0)  # the order holds only what its own line takes; the cart keeps what the shopper asked
	balance = get_balance(doc.get("party_name"), doc.company)
	if not balance or not balance["points"]:
		return False
	company_currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	if doc.get("currency") and doc.currency != company_currency:
		return False
	doc.calculate_taxes_and_totals()
	total = flt(doc.grand_total)
	points = min(wanted, balance["points"])
	if money(points * balance["factor"]) > total:
		points = int(total / balance["factor"])
	value = money(points * balance["factor"])
	if points <= 0 or value <= 0:
		return False
	program = frappe.get_cached_doc("Loyalty Program", balance["program"])
	doc.append(
		"taxes",
		{
			"charge_type": "Actual",
			"account_head": program.expense_account,
			"cost_center": program.cost_center
			or frappe.get_cached_value("Company", doc.company, "cost_center"),
			"description": _("Loyalty points"),
			"tax_amount": -value,
			MARKER: KIND,
		},
	)
	doc.set(USED, points)
	doc.set(VALUE, value)
	doc.calculate_taxes_and_totals()
	doc.flags._commera_totals_calculated = True
	return True


def is_paid_by_points(quotation) -> bool:
	"""Nothing left to charge once the points took their part."""
	if not get_points_rows(quotation):
		return False
	disabled = cint(quotation.is_rounded_total_disabled())
	return flt(quotation.grand_total if disabled else quotation.rounded_total, 2) <= 0


def get_cart_state(cart, quotation) -> dict | None:
	"""For the cart page: the balance of the signed-in shopper, what the cart takes of it and what it earns."""
	earn = get_earn_estimate(quotation.net_total)
	balance = get_balance(get_portal_customer(cart.user), quotation.company)
	if not balance or not (balance["usable"] or cart.get(USED)):
		return {"earn": earn} if earn else None
	used = cint(quotation.get(USED))
	return {**balance, "used": used, "used_value": get_value_on(quotation), "earn": earn}


def get_net_after_points(quotation) -> float:
	"""The cart's total where prices are shown before tax: the points are a line of the totals, not of the net."""
	return max(flt(quotation.net_total) - get_value_on(quotation), 0)


def get_loyalty_block(cart, quotation) -> dict:
	"""The priced cart's "loyalty" key, only where there is something to say."""
	state = get_cart_state(cart, quotation)
	return {"loyalty": state} if state else {}


def get_earn_estimate(amount) -> dict | None:
	"""The points a purchase of `amount` earns, with their value: for the product page and the cart."""
	if not is_offered():
		return None
	settings = frappe.get_cached_doc(SETTINGS)
	guest = frappe.session.user == "Guest"
	if guest and not settings.show_to_guests:
		return None
	name = None
	if not guest and (customer := get_portal_customer(frappe.session.user)):
		name = frappe.db.get_value("Customer", customer, "loyalty_program")
	name = name or settings.loyalty_program
	if not name:
		return None
	program = frappe.get_cached_doc("Loyalty Program", name)
	rules = sorted(program.collection_rules, key=lambda rule: flt(rule.min_spent))
	factor = flt(rules[0].collection_factor) if rules else 0
	points = int(flt(amount) / (factor or 1.0))
	if points <= 0:
		return None
	return {"points": points, "value": money(points * flt(program.conversion_factor))}


def get_my_points() -> dict | None:
	"""The account page: the balance and the latest moves of the signed-in shopper's points."""
	if frappe.session.user == "Guest":
		return None
	customer = get_portal_customer(frappe.session.user)
	balance = get_balance(customer, get_cart_company())
	if not balance:
		return None
	history = frappe.get_all(
		"Loyalty Point Entry",
		filters={
			"customer": customer,
			"loyalty_program": balance["program"],
			"posting_date": ["<=", today()],
		},
		fields=["posting_date", "loyalty_points", "invoice_type", "invoice", "expiry_date"],
		order_by="creation desc",
		limit=30,
	)
	return {**balance, "history": history}
