# //// Neoffice — added file (no upstream equivalent)
"""The history of a discount, which is the ERP's Pricing Rule here: what was recorded of the rule, said with the names of the
screen's own fields, so that upstream's activity.py tells it in the words of the form."""

import frappe
from frappe.translate import print_language
from frappe.utils.data import cint

from commera.discounts import records
from commera.discounts.shop_discount import PERCENTAGE

PREFIX = records.shop_field("")
SAME_VALUE = {"title": "title", "currency": "currency", "valid_from": "starts_on", "valid_upto": "ends_on"}
# The fields of the screen that sit in the ERP's own columns, as upstream's record typed them.
NATIVE_TYPES = {
	"title": "Data",
	"currency": "Link",
	"starts_on": "Date",
	"ends_on": "Date",
	"value_type": "Select",
	"value": "Float",
}


class ShopRuleHistory:
	"""Added to the ERP's Pricing Rule (neoffice_hooks.extend_doctype_class)."""

	def get_additional_activities(self) -> list[dict]:
		if not self.get(records.SHOP):
			return []
		from commera.discounts.activity import get_discount_activities

		return get_discount_activities(as_discount(self))


def keep_history(rule, method=None):
	"""The ERP records no change of a Pricing Rule; those of the shop's are, and its other rules stay as they were."""
	before = rule.get_doc_before_save()
	if (
		not rule.get(records.SHOP)
		or not before
		or rule.flags.ignore_version
		or rule.meta.get("track_changes")
	):
		return
	version = frappe.new_doc("Version")
	# A version keeps a choice in the words of who made it: read_version and activity.py know the choice itself.
	with print_language("en"):
		has_changed = version.update_version_info(before, rule)
	if has_changed:
		version.insert(ignore_permissions=True)


def as_discount(rule) -> frappe._dict:
	discount = frappe._dict(records.as_values(rule), doctype=rule.doctype, owner=rule.owner)
	discount.meta = frappe._dict(get_field=lambda fieldname: describe_field(rule, fieldname))
	return discount


def describe_field(rule, fieldname: str) -> frappe._dict:
	fieldtype = NATIVE_TYPES.get(fieldname) or rule.meta.get_field(records.shop_field(fieldname)).fieldtype
	return frappe._dict(fieldname=fieldname, fieldtype=fieldtype)


def read_version(data: str | None) -> dict:
	"""A recorded change of the rule as a change of the discount. What only mirrors it (records.write) is left out."""
	data = frappe.parse_json(data or "{}")
	changed = {row[0]: (row[1], row[2]) for row in data.get("changed") or []}
	told = {SAME_VALUE[column]: changed[column] for column in SAME_VALUE if column in changed}
	told.update(
		{column.removeprefix(PREFIX): pair for column, pair in changed.items() if column.startswith(PREFIX)}
	)
	if "disable" in changed:
		told["enabled"] = tuple(0 if cint(value) else 1 for value in changed["disable"])
	if "rate_or_discount" in changed:
		told["value_type"] = tuple(
			PERCENTAGE if value == "Discount Percentage" else "Fixed Amount"
			for value in changed["rate_or_discount"]
		)
	if values := get_pair(changed, "discount_percentage", "discount_amount"):
		told["value"] = values
	told.update(read_minimum(changed))
	# A number never set goes from 0 to nothing when the rule is saved again: nobody removed it.
	told = {fieldname: pair for fieldname, pair in told.items() if any(pair)}
	return {
		"changed": [[fieldname, *pair] for fieldname, pair in told.items()],
		**{kind: read_rows(data.get(kind)) for kind in ("added", "removed", "row_changed")},
	}


def read_rows(rows: list | None) -> list:
	return [[row[0].removeprefix(PREFIX), *row[1:]] for row in rows or [] if row[0].startswith(PREFIX)]


def get_pair(changed: dict, *columns: str) -> tuple | None:
	"""(before, after) of one value the ERP keeps in the column of its kind, 0 in the other."""
	from commera.discounts.activity import parse_number

	pairs = [changed[column] for column in columns if column in changed]
	if not pairs:
		return None
	return tuple(next((pair[side] for pair in pairs if parse_number(pair[side])), 0) for side in (0, 1))


def read_minimum(changed: dict) -> dict:
	"""The ERP keeps a minimum as the one of its two numbers that is set; the screen also names which one it is."""
	from commera.discounts.activity import parse_number

	told = {
		fieldname: changed[column]
		for fieldname, column in (("minimum_subtotal", "min_amt"), ("minimum_quantity", "min_qty"))
		if column in changed
	}
	if told:
		amounts, quantities = told.get("minimum_subtotal", (0, 0)), told.get("minimum_quantity", (0, 0))
		told["minimum_requirement"] = tuple(
			"Subtotal" if parse_number(amount) else "Quantity" if parse_number(quantity) else "None"
			for amount, quantity in zip(amounts, quantities, strict=True)
		)
	return told
