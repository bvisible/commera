# //// Neoffice — added file (no upstream equivalent)
"""A test of the shop list on a site that already sells products reads its own two pages only: they get a brand of
their own, and every list read of the test is narrowed to it."""

from unittest.mock import patch

import frappe

from commera.sdk import catalog


def scope_to_the_two_pages(test) -> str:
	"""Give the two pages of a PromotionCase one brand, and narrow the list reads of `test` to it."""
	brand = frappe.get_doc({"doctype": "Brand", "brand": f"ZZ Scope {test.suffix}"}).insert(
		ignore_permissions=True
	)
	for code in (test.item_template, *test.size_item_codes, test.second_template, test.second_size):
		frappe.db.set_value("Item", code, "brand", brand.name)
	original = catalog.list_products

	def scoped(*arguments, **filters):
		if not filters.get("brands"):
			filters["brands"] = [brand.name]
		return original(*arguments, **filters)

	patcher = patch.object(catalog, "list_products", scoped)
	patcher.start()
	test.addCleanup(patcher.stop)
	test.refresh()
	return brand.name
