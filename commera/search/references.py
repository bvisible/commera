# //// Neoffice — added file (no upstream equivalent): a product found by a code typed whole.
"""Barcode, manufacturer's part number, size code or, if the shop allows it, supplier's reference.
The reference only finds: it is never shown on a page, since it would name the shop's supplier."""

import re

import frappe
from frappe.utils.caching import request_cache

# Shorter than this, a code is a fragment of something else ("12", "XL")
SHORTEST = 3


@request_cache
def referenced_products(term: str) -> list[str]:
	"""Published products carrying exactly `term` (a barcode also without its spaces and dashes)."""
	term = (term or "").strip()
	if len(term) < SHORTEST:
		return []
	items = referenced_items(term)
	if not items:
		return []
	by_size = frappe.get_all(
		"Color Size Item",
		filters={"parenttype": "Style Attribute Variant", "item_code": ["in", items]},
		pluck="parent",
	)
	# A code on the model finds each of its colours.
	by_model = frappe.get_all("Style Attribute Variant", filters={"item_style": ["in", items]}, pluck="name")
	if not by_size and not by_model:
		return []
	return frappe.get_all(
		"Style Attribute Variant",
		filters={"name": ["in", sorted({*by_size, *by_model})], "is_published": 1},
		pluck="name",
	)


def referenced_items(term: str) -> list[str]:
	compact = re.sub(r"[\s-]+", "", term)
	items = set(frappe.get_all("Item", filters={"name": term}, pluck="name"))
	items.update(
		frappe.get_all(
			"Item Barcode",
			filters={"parenttype": "Item", "barcode": ["in", sorted({term, compact})]},
			pluck="parent",
		)
	)
	items.update(frappe.get_all("Item", filters={"default_manufacturer_part_no": term}, pluck="name"))
	items.update(
		frappe.get_all("Item Manufacturer", filters={"manufacturer_part_no": term}, pluck="item_code")
	)
	if frappe.db.get_single_value("Commera Settings", "search_supplier_references"):
		items.update(
			frappe.get_all(
				"Item Supplier", filters={"parenttype": "Item", "supplier_part_no": term}, pluck="parent"
			)
		)
	return sorted(item for item in items if item)
