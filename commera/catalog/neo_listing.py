# //// Neoffice — added file (no upstream equivalent)
"""What we ask of the Products list beside upstream's (listing.py)."""

import frappe
from frappe.query_builder.functions import Count
from frappe.utils.data import cint

from commera.catalog import listing as upstream
from commera.catalog.completeness import get_products_to_complete


def count_to_complete(search=None, collection=None, conditions: list | str | None = None, shop=None) -> int:
	"""The « To complete » tab's size under the screen's search and filters. Asked for once the list is on screen: it reads the
	whole catalogue the first time after a change."""
	if not (products := get_products_to_complete()):
		return 0
	conditions = upstream.parse_product_conditions(conditions)
	query = upstream.get_products_query(search, collection, disabled=0, published=None, shop=shop)
	query = query.where(frappe.qb.DocType("Item").name.isin(products))
	if conditions:
		return len(upstream.get_matching_product_rows(query, conditions, "updated", "desc"))
	return cint(query.select(Count("*")).run()[0][0])
