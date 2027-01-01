# //// Neoffice — added file (no upstream equivalent)
"""What the shop tells a search engine of its products and its lists."""

import frappe
from frappe import _
from frappe.utils import cstr

from commera.discovery import seo as upstream


# What a size is to a search engine: on backorder comes before in stock.
def get_availability(variant: dict) -> str:
	if variant.get("backorder"):
		return "BackOrder"
	return "InStock" if variant["available"] else "OutOfStock"


# The same products in another order or subset: not a page to index.
LISTING_FILTERS = ("colors", "sizes", "subcategory", "min", "max", "has_discount", "min_discount", "sort_by")


def read_listing_filters(handle) -> tuple[bool, str | None]:
	"""Whether the address filters the listing, and the brand when it is the only thing it asks for."""
	form = frappe.form_dict
	brands = [brand for brand in cstr(form.get("brands")).split(",") if brand]
	filtered = any(form.get(name) for name in LISTING_FILTERS) or len(brands) > 1 or bool(brands and handle)
	# nor is a list narrowed on an attribute (option_filters.py) or a field the merchant chose (custom_facets.py).
	filtered = filtered or any(form.get(name) for name in form if cstr(name).startswith(("f_", "option.")))
	# only a brand the shop knows makes a page: typed words would be indexed as its title.
	filtered = filtered or bool(brands and not frappe.db.exists("Brand", brands[0]))
	return filtered, brands[0] if brands and not filtered else None


# Added function (no upstream equivalent): see build_collection_seo
def get_default_category_description(category: str) -> str:
	return upstream.truncate_description(
		_("Discover {0} at {1}.").format(category, upstream.get_store_name())
	)


# What the hook above gathers. A provider that fails must not take the rest away.
def store_nodes(organization: dict) -> list[dict]:
	nodes = []
	for method in frappe.get_hooks("commera_store_json_ld"):
		try:
			node = frappe.get_attr(method)(organization)
		except Exception:
			frappe.log_error(title="SEO store JSON-LD provider failed")
			continue
		if node:
			nodes.append({"@context": "https://schema.org", **node})
	return nodes
