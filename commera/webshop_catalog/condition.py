# //// Neoffice — added file (no upstream equivalent): a second-hand unit is never announced as new.
"""`Item.item_condition` is the field the webshop wrote on a used unit. Commera reads it wherever it exists."""

import frappe
from frappe import _
from frappe.utils import create_batch

from commera.utils import IN_CLAUSE_CHUNK_SIZE

FIELD = "item_condition"
# The webshop's own words, and what Google's feed and schema.org call them. Anything else is new.
FEED_VALUES = {"Second-hand": "used", "Refurbished": "refurbished"}
SCHEMA_URLS = {
	"Second-hand": "https://schema.org/UsedCondition",
	"Refurbished": "https://schema.org/RefurbishedCondition",
}


def get_conditions(item_codes) -> dict[str, str]:
	"""The used and refurbished items among `item_codes`; an item not listed is new."""
	codes = [code for code in item_codes if code]
	if not codes or not frappe.get_meta("Item").has_field(FIELD):
		return {}
	conditions = {}
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		conditions.update(
			frappe.get_all(
				"Item",
				filters={"name": ("in", chunk), FIELD: ("in", list(SCHEMA_URLS))},
				fields=["name", FIELD],
				as_list=True,
			)
		)
	return conditions


def add_conditions(variants: list[dict]):
	"""Name a used or refurbished size's condition on its answer; a new one carries nothing."""
	conditions = get_conditions([variant["id"] for variant in variants])
	for variant in variants:
		if condition := conditions.get(variant["id"]):
			variant["condition"] = _(condition)
