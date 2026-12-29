# //// Neoffice — added file (no upstream equivalent). The "codes" step of the webshop migration.
"""The old shop's live codes are ERP Coupon Codes already: their Pricing Rule becomes a shop rule, and what the shop
cannot do is reported. A gift card is not a discount (commera_loyalty); the till counts on the same coupons."""

import frappe
from frappe import _
from frappe.utils.data import cint, flt, getdate, today

from commera.discounts import records
from commera.discounts.codes import normalize_code

RULE = "Pricing Rule"
# A rule that sets one of these asks for something a shop discount cannot: it is reported, not guessed.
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
	"""Make the rule of every live code a shop rule."""
	adopted = journal.setdefault("codes", {}).setdefault("adopted", {})
	report = {"created": [], "not_taken": {}}
	for coupon in get_live_coupons():
		code = normalize_code(coupon.coupon_code)
		name = coupon.pricing_rule
		if not code or code in adopted.get(name, {}).get("codes", []):
			continue
		if name not in adopted:
			if records.is_shop_rule(name):
				continue  # made by the shop: nothing to take
			try:
				adopted[name] = {"condition": take_rule(name), "codes": []}
			except NotTaken as refusal:
				report["not_taken"][code] = str(refusal)
				continue
		adopted[name]["codes"].append(code)
		report["created"].append(code)
	return report


def find_not_taken() -> list[str]:
	"""The live codes a takeover started now would leave behind. Nothing is written."""
	left = []
	for code, rule in get_codes_of_others().items():
		try:
			as_settings(frappe.get_doc(RULE, rule))
		except NotTaken:
			left.append(code)
	return left


def get_codes_of_others() -> dict[str, str]:
	"""{live code no discount of the shop answers for: its rule}. Of a rule switched off, it gave nothing before either."""
	rules = {normalize_code(coupon.coupon_code): coupon.pricing_rule for coupon in get_live_coupons()}
	return {
		code: rule
		for code, rule in rules.items()
		if code and not records.is_shop_rule(rule) and not frappe.get_cached_value(RULE, rule, "disable")
	}


def take_rule(name: str) -> str | None:
	"""Makes it a shop rule; returns the condition it had, for the way back."""
	rule = frappe.get_doc(RULE, name)
	records.adopt(name, as_settings(rule))
	return rule.condition


def undo_codes(journal: dict) -> dict:
	"""Give each rule back to the ERP's engine."""
	removed = []
	for name, before in journal.get("codes", {}).get("adopted", {}).items():
		if frappe.db.exists(RULE, name):
			records.release(name, before["condition"])
			removed += before["codes"]
	journal.pop("codes", None)
	return {"removed": removed, "switched_off": []}


def refuse_used_up_code(quotation, code: str) -> str | None:
	"""commera_hooks["validate_discount_code"]: the till may have taken the last use of the ERPNext coupon."""
	filters = {"coupon_code": code, "coupon_type": "Promotional"}
	coupon = frappe.db.get_value("Coupon Code", filters, ["used", "maximum_use"], as_dict=True)
	if coupon and cint(coupon.maximum_use) and cint(coupon.used) >= cint(coupon.maximum_use):
		return _("{0} has been used up by other orders.").format(code)
	return None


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


def as_settings(rule) -> dict:
	"""What the screen holds that the rule does not say by itself; its value, dates and minimum stay its own."""
	company = frappe.db.get_single_value("Commera Settings", "company")
	if rule.disable or not rule.selling:
		raise NotTaken("its Pricing Rule is switched off")
	if rule.company and rule.company != company:
		raise NotTaken("it belongs to another company")
	if rule.price_or_product_discount != "Price" or rule.rate_or_discount == "Rate":
		raise NotTaken("it gives a fixed price or a free item")
	if asked := [name for name in UNSUPPORTED if rule.get(name)]:
		raise NotTaken(f"it has a condition the shop does not have: {', '.join(asked)}")
	if flt(rule.min_qty) and flt(rule.min_amt):
		raise NotTaken("it asks for both a quantity and an amount")
	percentage = rule.rate_or_discount == "Discount Percentage"
	if not flt(rule.discount_percentage if percentage else rule.discount_amount):
		raise NotTaken("it gives nothing off")
	return {"method": "Code", **targets_of(rule), **eligibility_of(rule)}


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


def eligibility_of(rule) -> dict:
	# The holder of one coupon is checked on the coupon (discounts/selection.py), not on its rule.
	if rule.applicable_for == "Customer":
		return {"eligibility": "Specific Customers", "customers": [{"customer": rule.customer}]}
	if rule.applicable_for == "Customer Group":
		return {
			"eligibility": "Customer Groups",
			"customer_groups": [{"customer_group": rule.customer_group}],
		}
	if rule.applicable_for:
		raise NotTaken(f"it is kept for one {rule.applicable_for}")
	return {"eligibility": "Everyone"}
