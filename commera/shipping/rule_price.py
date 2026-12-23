# //// Neoffice — added file (no upstream equivalent)
"""Price a delivery option from an ERP Shipping Rule, as the rule prices a sales document."""

import frappe
from frappe.model.document import Document
from frappe.utils.data import cint, cstr, flt

from commera.shipping.coverage import ships_to_address
from commera.shipping.pricing import get_covering_band
from commera.shipping.shown_total import CONSTRAINTS, get_judged_total, judging

CONSTRAINT_METHOD = "get_shipping_amount_from_multiple_constraints"


def get_option_rule(title: str | None) -> str | None:
	"""The Shipping Rule that prices this delivery option, if one does."""
	return frappe.db.get_value("Shipping Service", title, "custom_shipping_rule") if title else None


def price_rule_row(service: dict, quotation) -> dict | None:
	rows = get_rule_rows(quotation, service["custom_shipping_rule"]) if quotation else None
	if rows is None:
		return None
	amount = flt(sum(row["tax_amount"] for row in rows), 2)
	return {
		"title": service["title"],
		"description": cstr(service.get("delivery_time") or service.get("description")),
		"provider": None,
		"service_code": cstr(service.get("service_code")),
		"amount": amount,
		"is_free": not amount,
		"is_live_rate": False,
	}


def get_option_rows(quotation, title: str, amount: float) -> list[dict]:
	"""The rows of the rule behind this option, scaled to what the buyer pays after a delivery discount."""
	rule_name = get_option_rule(title)
	rows = get_rule_rows(quotation, rule_name) if rule_name else None
	total = sum(row["tax_amount"] for row in rows or [])
	if not total:
		return []
	precision = quotation.precision("grand_total")
	for row in rows[1:]:
		row["tax_amount"] = flt(row["tax_amount"] * amount / total, precision)
	rows[0]["tax_amount"] = flt(amount - sum(row["tax_amount"] for row in rows[1:]), precision)
	return rows


def delivers(quotation, rule_name: str) -> bool:
	"""The store rule can go on this cart: it ships to the address, and the ERP can compute it."""
	return ships_to_address(quotation, rule_name) and can_price_rule(quotation, rule_name)


def can_price_rule(quotation, rule_name: str) -> bool:
	"""False when the ERP refuses to compute the rule for this cart, as for a unit with no conversion factor."""
	rule = frappe.get_cached_doc("Shipping Rule", rule_name)
	if rule.calculate_based_on != CONSTRAINTS:
		return True
	if not isinstance(quotation, Document):
		quotation = frappe.get_doc("Quotation", quotation.name)
	shown = len(frappe.local.message_log)
	try:
		get_rule_amount(rule, quotation)
	except frappe.ValidationError:
		log_unpriced_rule(shown)
		return False
	return True


def log_unpriced_rule(shown: int) -> None:
	"""The ERP's message names what the merchant has to fix: it goes to the Error Log, not to the buyer."""
	del frappe.local.message_log[shown:]
	frappe.log_error("Delivery option could not be priced by its shipping rule", frappe.get_traceback())


def get_rule_rows(quotation, rule_name: str) -> list[dict] | None:
	"""The tax rows the rule adds to this cart, or None when it does not deliver it."""
	rule = get_shop_rule(rule_name, quotation)
	if not rule:
		return None
	shown = len(frappe.local.message_log)
	try:
		amount = get_rule_amount(rule, quotation)
		return None if amount is None else build_rows(rule, quotation, amount)
	except Exception:
		log_unpriced_rule(shown)
		return None


def get_shop_rule(rule_name: str, quotation):
	try:
		rule = frappe.get_cached_doc("Shipping Rule", rule_name)
	except frappe.DoesNotExistError:
		return None
	if rule.disabled or rule.shipping_rule_type != "Selling" or rule.company != quotation.company:
		return None
	if not cint(rule.get("custom_offer_in_shop")):
		return None
	return rule if ships_to_address(quotation, rule.name) else None


def get_rule_amount(rule, quotation) -> float | None:
	"""In the cart's currency. None: the cart falls outside every bracket of the rule."""
	if rule.calculate_based_on == CONSTRAINTS:
		# Weight and size brackets are a mode of our ERPNext fork.
		if not hasattr(rule, CONSTRAINT_METHOD):
			return None
		quotation._applied_constraint_group = quotation._constraint_groups = None
		with judging(rule, quotation):
			amount = getattr(rule, CONSTRAINT_METHOD)(quotation)
		if not any(group["valid"] for group in (quotation._constraint_groups or {}).values()):
			return None
	elif rule.calculate_based_on == "Fixed":
		amount = rule.shipping_amount
	else:
		by_weight = rule.calculate_based_on == "Net Weight"
		value = flt(quotation.total_net_weight) if by_weight else get_judged_total(quotation, rule)
		if not get_covering_band(rule.conditions, value):
			return None
		amount = rule.get_shipping_amount_from_rules(value)
	return flt(flt(amount) / (flt(quotation.conversion_rate) or 1.0), 2)


def build_rows(rule, quotation, amount: float) -> list[dict]:
	"""What ERPNext writes for this amount, the charge and on our fork its VAT, leaving the cart as it was."""
	if not amount:
		return []
	saved = (quotation.taxes, quotation.shipping_rule, quotation.get("shipping_rule_rate"))
	quotation.taxes = []
	try:
		rule.add_shipping_rule_to_tax_table(quotation, amount)
		written = quotation.taxes
	finally:
		quotation.taxes, quotation.shipping_rule, quotation.shipping_rule_rate = saved
	precision = quotation.precision("grand_total")
	return [
		{
			"account_head": row.account_head,
			"cost_center": row.cost_center,
			"description": row.description,
			"tax_amount": flt(row.tax_amount, precision),
		}
		for row in written
	]
