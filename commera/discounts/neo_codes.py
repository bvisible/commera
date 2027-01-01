# //// Neoffice — added file (no upstream equivalent)
"""A code of the shop is ERPNext's Coupon Code."""

import frappe
from frappe import _
from frappe.utils.data import add_days, cint, today

from commera.discounts import codes as upstream

# A shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
MAX_CODE_LENGTH = 64


# A shop code is an ERP Coupon Code on a Pricing Rule the shop applies (discounts/records.py).
def get_coupon(code: str, fields: list[str] | None = None, for_update: bool = False) -> frappe._dict | None:
	fields = fields or [
		"name",
		"pricing_rule",
		"used",
		"maximum_use",
		"valid_from",
		"valid_upto",
		"customer",
		"custom_shop_generated",
	]
	return frappe.db.get_value(
		"Coupon Code",
		{"coupon_code": upstream.normalize_code(code)},
		fields,
		as_dict=True,
		for_update=for_update,
	)


def get_code_rule(code: str, or_retired: bool = False) -> str | None:
	"""The shop's Pricing Rule a code is of; one that was replaced gives it only to who reads past orders."""
	coupon = get_coupon(code, ["pricing_rule", "custom_shop_retired"])
	if not coupon or not coupon.pricing_rule or (coupon.custom_shop_retired and not or_retired):
		return None
	is_shop_rule = frappe.get_cached_value("Pricing Rule", coupon.pricing_rule, "custom_applied_by_shop")
	return coupon.pricing_rule if is_shop_rule else None


def retire(coupon: str):
	"""A used code that was replaced stays for its orders. The till and the ERP read no mark of ours: to them it has run out."""
	values = {"custom_shop_retired": 1, "valid_upto": add_days(today(), -1)}
	frappe.db.set_value("Coupon Code", coupon, values)


def put_back(coupon: str, rule: str):
	values = {"custom_shop_retired": 0, **code_terms(frappe.get_cached_doc("Pricing Rule", rule))}
	frappe.db.set_value("Coupon Code", coupon, values)


def validate_code_shape(code: str):
	if not code or len(code) > MAX_CODE_LENGTH or any(char.isspace() for char in code):
		frappe.throw(_("A code needs 1 to {0} characters and no spaces.").format(MAX_CODE_LENGTH))
	# Frappe refuses them in a record's name, with a message no shop owner can read.
	# a character a record's name cannot hold
	if "<" in code or ">" in code:
		frappe.throw(_("A code cannot contain < or >."))


def code_terms(rule) -> dict:
	"""What the till and the ERP read on a code itself: the discount's dates and its one customer."""
	return {
		"valid_from": rule.valid_from or None,
		# Neither looks at the rule's "Disable": the code of a switched-off discount has run out.
		"valid_upto": add_days(today(), -1) if cint(rule.disable) else rule.valid_upto or None,
		"customer": rule.customer if rule.applicable_for == "Customer" else None,
	}


# A Coupon Code of a shop rule keeps the shop's shape, whoever writes it (screen or desk).
def keep_shop_coupon(coupon, method=None):
	previous = coupon.get_doc_before_save()
	if previous and cint(coupon.used) and coupon.pricing_rule != previous.pricing_rule:
		if frappe.get_cached_value("Pricing Rule", previous.pricing_rule, "custom_applied_by_shop"):
			frappe.throw(_("{0} has been used, so it stays with its discount.").format(coupon.coupon_code))
	rule = coupon.pricing_rule and frappe.db.get_value(
		"Pricing Rule", coupon.pricing_rule, ["custom_applied_by_shop", "custom_shop_method"], as_dict=True
	)
	if not rule or not rule.custom_applied_by_shop:
		return
	coupon.coupon_code = upstream.normalize_code(coupon.coupon_code)
	# One of the former shop may hold a space, and the ERP saves the coupon to count the order just paid with it.
	if not previous or upstream.normalize_code(previous.coupon_code) != coupon.coupon_code:
		validate_code_shape(coupon.coupon_code)
	if rule.custom_shop_method != "Code":
		frappe.throw(_("Only a code discount takes codes."))
