# //// Neoffice — added file (no upstream equivalent). The "codes" step of the webshop migration.
"""The old shop's live promotional codes (ERPNext Coupon Code and its Pricing Rule) as Commera discounts.

Commera reads only its own codes, so a code a customer holds would stop working at the switch, in silence.
The ERPNext rows stay as they are (the till and the desk keep using them). A gift card is not a discount: it is
spent through its balance (commera_loyalty).
"""

import frappe
from frappe import _
from frappe.utils.data import cint, flt, getdate, today

from commera.core import latest_committed_reads
from commera.discounts.codes import normalize_code

DISCOUNT = "Commera Discount"
CODE = "Commera Discount Code"
# A rule that sets one of these asks for something a Commera discount cannot: it is reported, not guessed.
UNSUPPORTED = (
	"territory",
	"campaign",
	"sales_partner",
	"for_price_list",
	"max_qty",
	"max_amt",
	"apply_rule_on_other",
	"mixed_conditions",
	"condition",
	"warehouse",
	"is_cumulative",
)
TARGETS = {
	"Item Code": ("items", "item_code", "Item"),
	"Item Group": ("item_groups", "item_group", "Item Group"),
	"Brand": ("brands", "brand", "Brand"),
}


class NotTaken(Exception):
	pass


def run_codes(journal: dict) -> dict:
	"""Make a Commera discount for every live code that has none yet."""
	created = journal.setdefault("codes", {}).setdefault("created", {})
	report = {"created": [], "not_taken": {}}
	for coupon in get_live_coupons():
		code = normalize_code(coupon.coupon_code)
		if not code or frappe.db.exists(CODE, code):
			continue
		rule = frappe.get_doc("Pricing Rule", coupon.pricing_rule)
		try:
			values = as_discount(coupon, rule)
		except NotTaken as refusal:
			report["not_taken"][code] = str(refusal)
			continue
		discount = frappe.get_doc({"doctype": DISCOUNT, **values})
		discount.flags.code = code
		discount.insert(ignore_permissions=True)
		created[code] = discount.name
		report["created"].append(code)
	return report


def undo_codes(journal: dict) -> dict:
	"""Delete what the step made; a discount an order used is kept for its records, and switched off."""
	removed, switched_off = [], []
	for code, name in journal.get("codes", {}).get("created", {}).items():
		if not frappe.db.exists(DISCOUNT, name):
			continue
		if frappe.db.exists("Commera Discount Use", {"discount": name}):
			frappe.db.set_value(DISCOUNT, name, "enabled", 0)
			switched_off.append(code)
		else:
			frappe.delete_doc(DISCOUNT, name, ignore_permissions=True)
			removed.append(code)
	journal.pop("codes", None)
	return {"removed": removed, "switched_off": switched_off}


def get_till_coupon(code: str, for_update: bool = False) -> frappe._dict | None:
	"""The ERPNext coupon a code was taken from: the till and the desk still spend it."""
	filters = {"coupon_code": code, "coupon_type": "Promotional"}
	fields = ["name", "used", "maximum_use"]
	return frappe.db.get_value("Coupon Code", filters, fields, as_dict=True, for_update=for_update)


def get_used_up_reason(code: str, for_update: bool = False) -> str | None:
	coupon = get_till_coupon(code, for_update)
	if coupon and cint(coupon.maximum_use) and cint(coupon.used) >= cint(coupon.maximum_use):
		return _("{0} has been used up by other orders.").format(code)
	return None


def refuse_used_up_code(quotation, code: str) -> str | None:
	"""commera_hooks["validate_discount_code"]: the till may have taken the last use."""
	return get_used_up_reason(code)


def count_uses(codes: set[str]) -> None:
	"""An order's codes count on the till's coupon too: one number of uses for both."""
	for code in sorted(codes):
		with latest_committed_reads():
			coupon = get_till_coupon(code, for_update=True)
			if coupon and cint(coupon.maximum_use):
				used = cint(coupon.used) + 1
				frappe.db.set_value("Coupon Code", coupon.name, "used", used, update_modified=False)


def get_live_coupons() -> list:
	meta = frappe.get_meta("Coupon Code")
	fields = [
		"coupon_name",
		"coupon_code",
		"pricing_rule",
		"customer",
		"maximum_use",
		"used",
		"valid_from",
		"valid_upto",
	]
	cards = [name for name in ("pos_next_gift_card", "gift_card_amount") if meta.has_field(name)]
	rows = frappe.get_all(
		"Coupon Code",
		filters={"coupon_type": "Promotional", "pricing_rule": ["is", "set"]},
		fields=[*fields, *cards],
		order_by="creation",
	)
	return [
		row
		for row in rows
		if not any(flt(row.get(name)) for name in cards)
		and not (cint(row.maximum_use) and cint(row.used) >= cint(row.maximum_use))
		and not (row.valid_upto and getdate(row.valid_upto) < getdate(today()))
	]


def as_discount(coupon, rule) -> dict:
	company = frappe.db.get_single_value("Commera Settings", "company")
	currency = frappe.get_cached_value("Company", company, "default_currency")
	if rule.disable or not rule.selling:
		raise NotTaken("its Pricing Rule is switched off")
	if rule.company and rule.company != company:
		raise NotTaken("it belongs to another company")
	if rule.price_or_product_discount != "Price" or rule.rate_or_discount == "Rate":
		raise NotTaken("it gives a fixed price or a free item")
	if asked := [name for name in UNSUPPORTED if rule.get(name)]:
		raise NotTaken(f"it has a condition Commera does not have: {', '.join(asked)}")
	if flt(rule.min_qty) and flt(rule.min_amt):
		raise NotTaken("it asks for both a quantity and an amount")
	percentage = rule.rate_or_discount == "Discount Percentage"
	values = {
		"title": coupon.coupon_name,
		"method": "Code",
		"enabled": 1,
		"value_type": "Percentage" if percentage else "Fixed Amount",
		"value": flt(rule.discount_percentage if percentage else rule.discount_amount),
		"currency": rule.currency or currency,
		"usage_limit": cint(coupon.maximum_use) - cint(coupon.used) if cint(coupon.maximum_use) else 0,
		"starts_on": latest(coupon.valid_from, rule.valid_from),
		"ends_on": earliest(coupon.valid_upto, rule.valid_upto),
		**targets_of(rule),
		**minimum_of(rule),
		**eligibility_of(coupon, rule),
	}
	if not values["value"]:
		raise NotTaken("it gives nothing off")
	return values


def targets_of(rule) -> dict:
	if rule.apply_on == "Transaction":
		return {"discount_type": "Amount Off Order"}
	table, field, target_type = TARGETS[rule.apply_on]
	targets = [
		{"role": "Applies To", "target_type": target_type, "target": row.get(field)}
		for row in rule.get(table)
		if row.get(field)
	]
	if not targets:
		raise NotTaken("it names no product")
	return {
		"discount_type": "Amount Off Products",
		"applies_to": "Specific Brands" if target_type == "Brand" else "Specific Products",
		"targets": targets,
		"fixed_applies_to": "Each Item",
	}


def minimum_of(rule) -> dict:
	if flt(rule.min_amt):
		return {"minimum_requirement": "Subtotal", "minimum_subtotal": flt(rule.min_amt)}
	if flt(rule.min_qty):
		return {"minimum_requirement": "Quantity", "minimum_quantity": cint(rule.min_qty)}
	return {"minimum_requirement": "None"}


def eligibility_of(coupon, rule) -> dict:
	customer = coupon.customer or (rule.applicable_for == "Customer" and rule.customer)
	if customer:
		return {"eligibility": "Specific Customers", "customers": [{"customer": customer}]}
	if rule.applicable_for == "Customer Group":
		return {
			"eligibility": "Customer Groups",
			"customer_groups": [{"customer_group": rule.customer_group}],
		}
	if rule.applicable_for:
		raise NotTaken(f"it is kept for one {rule.applicable_for}")
	return {"eligibility": "Everyone"}


def latest(*days):
	given = [getdate(day) for day in days if day]
	return max(given) if given else None


def earliest(*days):
	given = [getdate(day) for day in days if day]
	return min(given) if given else None
