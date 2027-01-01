# //// Neoffice — added file (no upstream equivalent). Loyalty points on the shop (commera_loyalty).
"""The points ERPNext holds, taken on a cart as a charge line below zero (`commera_cart_charge = "loyalty"`): they
pay, so the tax is unchanged. The order holds them, its invoice redeems them (points_orders.py); earning.py adds."""

from contextlib import nullcontext

import erpnext
import frappe
from frappe import _
from frappe.utils.data import cint, flt, today

SETTINGS = "Commera Loyalty Settings"
USED = "custom_loyalty_points"
VALUE = "custom_loyalty_amount"
MARKER = "commera_cart_charge"
KIND = "loyalty"
STEP = 10  # the balance is offered by tens, as the old shop did
MAKE_UP = "neoffice_points_to_make_up"  # neoffice_theme: hook, see read_make_up
FIRST_USED = "neoffice_points_as_first_used"  # neoffice_theme: hook, see as_first_used


def get_portal_customer(user: str) -> str | None:
	# Imported late: core loads the plugin registry, which loads the discounts that load this module.
	from commera.customers.party import get_cached_portal_customer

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


def read_make_up(customer: str, program: str, company: str, entries: tuple = ()) -> dict:
	"""The points this buyer used of what he returned since: the next ones he earns make up for them first (neoffice_theme,
	loyalty/sales.py). `left` is still to make up, `made` what the points of `entries` already did."""
	for path in frappe.get_hooks(MAKE_UP):
		return frappe.get_attr(path)(customer, program, company, entries)
	return {"left": 0, "made": 0}


def as_first_used(customer: str, company: str):
	"""A context: neoffice_theme moves the points that make up for a return to other lines. While the shop writes points outside
	of a return, they are where they were first taken."""
	for path in frappe.get_hooks(FIRST_USED):
		return frappe.get_attr(path)(customer, company)
	return nullcontext()


def money(amount: float) -> float:
	return flt(amount, cint(frappe.db.get_default("currency_precision")) or 2)


def get_balance(customer: str | None, company: str) -> dict | None:
	"""None when the shop offers no points to this customer."""
	if not customer or not is_offered():
		return None
	from commera.commera_loyalty.earning import is_banned

	program = get_program(customer, company)
	if not program or is_banned(customer, program):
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
	"""Points take the place of a discount code on the cart, and the reverse. A gift card pays what they leave."""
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
	cart.discount_codes = None


def get_points_rows(doc) -> list:
	return [row for row in doc.get("taxes") or [] if row.get(MARKER) == KIND]


def get_value_on(doc) -> float:
	"""What the points take off this document, as a positive amount."""
	return money(-sum(flt(row.tax_amount) for row in get_points_rows(doc)))


def as_discount_rows(amount: float, count: int = 0) -> list[dict]:
	"""The points' line of a summary, listed with the discounts. Its kind says that its label stands alone."""
	label = say_points(count) if count else _("Loyalty points")
	return [{"label": label, "amount": money(amount), "kind": "points"}] if amount > 0 else []


def get_points_discount_rows(doc) -> list[dict]:
	return as_discount_rows(get_value_on(doc), cint(doc.get(USED)))


def say_money(amount: float, rounded: bool = False) -> str:
	"""In the company's currency, the one the points are counted in. A level starts at CHF 500, without cents."""
	from commera.localization.formatter import Formatter

	currency = erpnext.get_company_currency(get_cart_company())
	whole = rounded and flt(amount, 2) == int(amount)
	return Formatter.current().money_text(amount, currency, precision=0 if whole else None)


def say_points(count: float) -> str:
	if count == 1:
		return _("1 point")
	# French keeps the singular below two: 1.5 point.
	words = _("{0} points", context="Fewer than two") if count < 2 else _("{0} points")
	return words.format(say_number(count))


def say_number(count: float) -> str:
	from commera.localization.formatter import Formatter

	precision = 0 if count == int(count) else 1 if flt(count, 1) == count else 2
	return Formatter.current().number(count, precision)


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
	"""Called at the end of the cart's pricing (discounts/pricing.py), for the saved cart and its preview: after the
	discounts, before the gift card, which pays what is left."""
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


def get_net_after_points(quotation) -> float:
	"""The cart's total where prices are shown before tax: the points are a line of the totals, not of the net."""
	return max(flt(quotation.net_total) - get_value_on(quotation), 0)


def get_my_points() -> dict | None:
	"""The balance of the signed-in shopper, None where the shop has no points for him."""
	if frappe.session.user == "Guest":
		return None
	return get_balance(get_portal_customer(frappe.session.user), get_cart_company())
