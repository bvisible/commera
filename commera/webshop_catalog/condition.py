# //// Neoffice — added file (no upstream equivalent): a second-hand unit is never announced as new.
"""New, refurbished or second-hand is said on the Website Item of the unit (shop_sheet.py), never on the Item."""

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.utils import create_batch
from pypika import Case

from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.webshop_catalog import shop_sheet

FIELD = shop_sheet.CONDITION
# The webshop's own words, and what Google's feed and schema.org call them. Anything else is new.
FEED_VALUES = {"Second-hand": "used", "Refurbished": "refurbished"}
SCHEMA_URLS = {
	"Second-hand": "https://schema.org/UsedCondition",
	"Refurbished": "https://schema.org/RefurbishedCondition",
}


def is_kept_on_the_item_too() -> bool:
	"""The webshop's own Website Item, on Frappe 15, takes its condition back from the Item at each save."""
	if not shop_sheet.has_field(FIELD) or not frappe.get_meta("Item").has_field(FIELD):
		return False
	return bool(frappe.get_meta(shop_sheet.WEBSITE_ITEM).get_field(FIELD).fetch_from)


def select_used(*fields, item_codes=None):
	"""A query of the used items, each with `fields` of its sheet, by the rule of shop_sheet.read_sizes: a size without a
	sheet of its own says what its model's says. For a site whose Website Item has the field (shop_sheet.has_field)."""
	item, sheet = DocType("Item").as_("used_item"), DocType(shop_sheet.WEBSITE_ITEM)
	own, model = sheet.as_("own_sheet"), sheet.as_("model_sheet")

	def said(field):
		return Case().when(own.name.isnotnull(), own[field]).else_(model[field])

	query = (
		frappe.qb.from_(item)
		.left_join(own)
		.on(own.item_code == item.name)
		.left_join(model)
		.on(model.item_code == item.variant_of)
		.select(item.name, *(said(field).as_(field) for field in fields))
		.where(said(FIELD).isin(list(FEED_VALUES)))
	)
	return query if item_codes is None else query.where(item.name.isin(item_codes))


def get_conditions(item_codes) -> dict[str, str]:
	"""The used and refurbished items among `item_codes`; an item not listed is new."""
	codes = [code for code in item_codes if code]
	if not codes or not shop_sheet.has_field(FIELD):
		return {}
	conditions = {}
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		conditions.update(select_used(FIELD, item_codes=chunk).run())
	return conditions


def add_conditions(variants: list[dict]):
	"""Name a used or refurbished size's condition on its answer; a new one carries nothing."""
	conditions = get_conditions([variant["id"] for variant in variants])
	for variant in variants:
		if condition := conditions.get(variant["id"]):
			variant["condition"] = _(condition)
