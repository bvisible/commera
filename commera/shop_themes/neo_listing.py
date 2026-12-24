# //// Neoffice — added file (no upstream equivalent)
"""The categories, the brands and the second-hand units of a product list."""

import frappe
from frappe.utils.data import cint

from commera.localization import get_route_path
from commera.shop_themes import listing as upstream
from commera.webshop_catalog import category_pages as webshop_category_pages
from commera.webshop_catalog.listing import OCCASIONS_PATH, get_brand_page
from commera.webshop_catalog.occasions import USED


# A listing narrowed to one brand and nothing else is that brand's page.
def get_brand_of_listing(context):
	brands = context.selected.brands
	if len(brands) != 1 or context.query or context.collection or context.subcategory:
		return None
	return get_brand_page(brands[0])


# The category tree of the list, with what a visitor finds in each category
# (webshop_catalog/category_pages.py). Empty on a text search.
def get_category_menu(context):
	tree = context.listing["facets"].get("categories") or []
	handle = context.collection["handle"] if context.collection else ""
	add_category_links(context, tree, handle)
	trail, children = webshop_category_pages.get_trail_and_children(tree, handle)
	return {
		"category_rows": webshop_category_pages.get_rows(tree),
		"category_all_url": upstream.get_listing_url(context, category=None, subcategory=None, page=None),
		"category_crumbs": [{"label": node["label"], "url": node["url"]} for node in trail],
		"category_children": children,
	}


def add_category_links(context, nodes, selected):
	for node in nodes:
		node["url"] = upstream.get_listing_url(context, category=node["value"], subcategory=None, page=None)
		node["selected"] = node["value"] == selected
		add_category_links(context, node["children"], selected)


# A tick of Commera Settings that a site may not have yet.
def is_set(fieldname) -> bool:
	return bool(cint(frappe.db.get_single_value("Commera Settings", fieldname, cache=True)))


# The second-hand page is this list narrowed to the second-hand products.
def is_asked_second_hand(form) -> bool:
	if form.get("condition") == USED:
		return True
	return bool(getattr(frappe.local, "request", None)) and get_route_path().strip("/") == OCCASIONS_PATH


# The address names the stock choice only where it differs from what the list opens on.
def get_stock_param(context):
	if context.selected.in_stock == context.in_stock_by_default:
		return None
	return "1" if context.selected.in_stock else "0"
