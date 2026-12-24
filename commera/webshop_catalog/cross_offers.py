# //// Neoffice — added file (no upstream equivalent)
"""The old shop's « Cross Sell Offers », proposed on a product's page beside the ones the merchant links (link_recommended).
« Bought together » is not copied: loyalty/recommendations.py counts it. An offer's discount stays the ERP rule it is."""

import frappe
from frappe.utils import cint, getdate, today

OFFER = "Cross Sell Offer"
# The old page showed no more of them.
SHOWN = 3


def get_offers() -> list[dict]:
	"""The offers every visitor sees today on a product's page, the merchant's first ones first."""
	if not frappe.db.exists("DocType", OFFER):
		return []
	rows = frappe.get_all(
		OFFER,
		filters={"enabled": 1, "show_on_product_page": 1},
		fields=["*"],
		order_by="priority desc, modified desc",
	)
	return [row for row in rows if not row.get("only_customer_group") and is_current(row)]


def is_current(row: dict) -> bool:
	day = getdate(today())
	starts, ends = row.get("valid_from"), row.get("valid_upto")
	return (not starts or getdate(starts) <= day) and (not ends or getdate(ends) >= day)


def get_offered_items(product: str, offers: list[dict]) -> list[str]:
	"""The items offered beside a product: by itself or a size of it, by its category or one above it, by its brand."""
	if not offers:
		return []
	item = frappe.db.get_value("Item", product, ["item_group", "brand"], as_dict=True)
	if not item:
		return []
	family = {product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name")}
	reasons = {
		"Item": family,
		"Item Group": get_group_line(item.item_group),
		"Brand": {item.brand} - {None, ""},
	}
	fields = {"Item": "trigger_item", "Item Group": "trigger_item_group", "Brand": "trigger_brand"}
	found = [
		row.offer_item
		for row in offers
		if row.trigger_type in fields and row.get(fields[row.trigger_type]) in reasons[row.trigger_type]
	]
	return [code for code in dict.fromkeys(found) if code not in family][:SHOWN]


def get_group_line(item_group: str | None) -> set[str]:
	"""A category and the ones above it."""
	bounds = (
		frappe.db.get_value("Item Group", item_group, ["lft", "rgt"], as_dict=True) if item_group else None
	)
	if not bounds:
		return {item_group} - {None, ""}
	return set(
		frappe.get_all(
			"Item Group",
			filters={"lft": ["<=", cint(bounds.lft)], "rgt": [">=", cint(bounds.rgt)]},
			pluck="name",
		)
	)
