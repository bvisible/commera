# //// Neoffice — added file (no upstream equivalent)
"""The shop's second-hand products: the "Second-hand" filter of the list and the /occasions page.
A unit is second-hand when its Website Item says Second-hand or Refurbished (see condition.py)."""

import frappe
from frappe.query_builder import DocType

from commera.webshop_catalog.facet_cache import cached_facet

# The shopper's word for the filter in the address: `?condition=used`.
USED = "used"
CACHE_DOMAINS = ("catalog", "prices", "stock", "discounts", "shop")
CACHE_SECONDS = 300


def is_asked(filters) -> bool:
	"""Whether this listing is narrowed to the second-hand products, as the shopper asked."""
	return bool(filters and filters.get("condition") == USED)


def variant_is_used(variant):
	"""The criterion on `Style Attribute Variant`: one of its sizes, or its Item, is second-hand.
	A site without Website Items holds no second-hand unit."""
	# condition.py imports commera.catalog.grid, which imports this module: read it when needed.
	from commera.webshop_catalog import condition, shop_sheet

	if not shop_sheet.has_field(condition.FIELD):
		return variant.name.isin([""])
	size, used_items = DocType("Color Size Item"), condition.select_used()
	of_sizes = (
		frappe.qb.from_(size)
		.select(size.parent)
		.where((size.parenttype == "Style Attribute Variant") & size.item_code.isin(used_items))
	)
	return variant.name.isin(of_sizes) | variant.item_style.isin(used_items)


def get_used_count(filters: dict) -> int:
	"""The visible second-hand products, under every filter but the second-hand one."""
	from commera.catalog.grid import get_product_base_query

	narrowed = {key: value for key, value in filters.items() if key != "condition"}
	variant = DocType("Style Attribute Variant")
	query = get_product_base_query(narrowed, join_sizes=False, join_item=False)
	rows = query.where(variant_is_used(variant)).select(variant.name).run(pluck=True)
	return len(set(rows))


def get_facets(filters: dict) -> dict:
	"""`{"condition": [{value, count}]}` for the shop list, `{}` when the list is a text search or no
	visible product is second-hand."""
	if filters.get("search"):
		return {}
	count = cached_facet(
		"used_facet", filters, CACHE_DOMAINS, lambda: get_used_count(filters), ttl=CACHE_SECONDS
	)
	return {"condition": [{"value": USED, "count": count}]} if count else {}
