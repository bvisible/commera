# //// Neoffice — added file (no upstream equivalent)
"""What our product lists add to upstream's (storefront/product_listing.py, read by both kinds of theme, and listing.py,
the page of ours): the merchant's choices for a list, his own filters, the stock, the second-hand units, the categories
and the brands. Upstream's code calls it, one line at each place. `listing` is a ProductListing."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera import closure, guest_gates, neo_option_filters
from commera.catalog.swatches import get_swatch_map
from commera.localization import get_route_path
from commera.neo_utils import finite_price
from commera.storefront.paging import DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS, get_page_size
from commera.webshop_catalog import category_pages as webshop_category_pages
from commera.webshop_catalog import discount_facet, filter_layout, ranking
from commera.webshop_catalog.listing import OCCASIONS_PATH, get_brand_page, opens_in_stock
from commera.webshop_catalog.occasions import USED

# The words of Commera Settings' `custom_default_sort` (the old shop's `default_product_sort`), in the list's own keys.
OPENING_SORTS = {
	"New arrivals": "new_arrival",
	"Price, low to high": "price_low",
	"Price, high to low": "price_high",
}


def add_selected(selected, form):
	"""What the address asks of our filters, on top of upstream's."""
	# "inf" or "nan" typed in the address is no bound.
	selected.min, selected.max = finite_price(form.get("min")), finite_price(form.get("max"))
	selected.update(neo_option_filters.get_selected(form))
	# Upstream's options by the parameter their boxes carry too, as every other filter is.
	selected.update({f"{neo_option_filters.OPTION_PREFIX}{name}": v for name, v in selected.options.items()})
	# A visitor of a shop that hides its prices has no price in the address either, nor a tranche, which tells one.
	if guest_gates.hides_prices():
		selected.min = selected.max = None
		selected.has_discount = False
		selected[discount_facet.KEY] = []
	asked = cstr(form.get("in_stock"))
	selected.in_stock = asked == "1" or (not asked and opens_in_stock())
	# Asked in the address, or by /occasions.
	selected.condition = USED if is_asked_second_hand(form) else ""
	# A brand whose name holds a comma is one value: the categories page links to it.
	brands = cstr(form.get("brands"))
	if "," in brands and frappe.db.exists("Brand", brands):
		selected.brands = [brands]
	return selected


def set_choices(listing, form):
	"""How the merchant opens his lists: on what is in stock or not, with the products a page he chose."""
	listing.in_stock_by_default = opens_in_stock()
	# A size asked in the address stays in the list's links: page 2 would repeat products.
	asked_size = cint(form.get("page_size"))
	listing.page_size_asked = asked_size if asked_size in PAGE_SIZE_OPTIONS else None
	# A page that asks for its own number of products keeps it.
	if listing.page_size == DEFAULT_PAGE_SIZE:
		listing.page_size = get_page_size()


def get_arguments(selected) -> dict:
	return {
		"in_stock": selected.in_stock,
		"condition": selected.condition,
		**neo_option_filters.get_arguments(selected),
	}


def get_cache_parts(arguments: dict) -> tuple:
	"""Our filters in the key of a kept page: a page kept for one is not another's."""
	fields = sorted(arguments["fields"].items())
	return (
		bool(arguments["in_stock"]),
		tuple(arguments["tags"]),
		arguments["condition"] or "",
		arguments["min_discount"] or 0,
		tuple((key, tuple(values)) for key, values in fields if values),
	)


def add_page_parts(context, listing):
	"""What our page shows around the products, once `context` holds upstream's keys (the products: `context.listing`)."""
	from commera.account_menu import quick_order_is_offered  # it imports the themes

	facets = context.listing["facets"]
	context.in_stock_by_default = listing.in_stock_by_default
	context.page_size_asked = listing.page_size_asked
	context.infinite_scroll = is_set("custom_infinite_scroll")
	context.filters_layout = filter_layout.get_filters_layout()
	context.filters_layout_flags = filter_layout.get_layout_flags(context.filters_layout)
	context.brand_page = get_brand_of_listing(listing)
	context.filter_items = neo_option_filters.get_theme_items(facets)
	context.undrawn_filters = neo_option_filters.get_undrawn(listing.selected, context.filter_items)
	# A colour of the filters is drawn with its swatch.
	context.swatches = get_swatch_map() if facets.get("options") or facets.get("colors") else {}
	context.update(get_category_menu(listing, facets.get("categories") or []))
	context.quick_order_offered = quick_order_is_offered()


def get_url_params(listing) -> dict:
	"""Our filters in the address of the list."""
	return {
		"in_stock": get_stock_param(listing),
		"condition": listing.selected.condition,
		**{key: ",".join(listing.selected[key]) for key in neo_option_filters.get_selected({})},
		"page_size": listing.page_size_asked,
	}


def get_reset_params(listing) -> dict:
	"""Our filters once "Reset" is clicked: every product, also those a shop's own stock tick would hide."""
	dropped = dict.fromkeys(("condition", *neo_option_filters.get_selected({})))
	return {**dropped, "in_stock": "0" if listing.in_stock_by_default else None}


def get_chips(listing) -> list[dict]:
	"""A chip for each of our filters that is asked, which drops it."""
	selected, chips = listing.selected, []
	if selected.in_stock:
		every = "0" if listing.in_stock_by_default else None
		chips.append({"key": "in_stock", "label": _("In stock"), "url": listing.get_url(in_stock=every)})
	if selected.condition:
		url = listing.get_url(condition=None)
		chips.append({"key": "condition", "label": _("Second-hand"), "url": url})
	for key in neo_option_filters.get_selected({}):
		for value in selected[key]:
			label = neo_option_filters.get_value_label(key, value)
			url = listing.get_url_without(key, selected[key], value)
			chips.append({"key": key, "label": label, "url": url})
	return chips


def offer_sorts(options: list[tuple], is_search: bool) -> list[tuple]:
	"""The orders of the list, the one it opens on first."""
	# No price sort for a visitor of a shop that hides its prices.
	if guest_gates.hides_prices():
		options = [option for option in options if option[0] not in guest_gates.PRICE_SORTS]
	if is_search:
		return options
	# The ranked order is offered, and opens the page, once a published page has a ranking.
	if ranking.is_in_use():
		options = [("default", _("Recommended")), *options]
	# The order chosen in Commera Settings opens the page, as on the old shop.
	chosen = OPENING_SORTS.get(guest_gates.get_rule("custom_default_sort"))
	return sorted(options, key=lambda option: option[0] != chosen)


# A listing narrowed to one brand and nothing else is that brand's page.
def get_brand_of_listing(listing):
	brands = listing.selected.brands
	if len(brands) != 1 or listing.query or listing.collection or listing.subcategory:
		return None
	return get_brand_page(brands[0])


# The category tree of the list, with what a visitor finds in each category
# (webshop_catalog/category_pages.py). Empty on a text search.
def get_category_menu(listing, tree):
	handle = listing.collection_handle or ""
	add_category_links(listing, tree, handle)
	trail, children = webshop_category_pages.get_trail_and_children(tree, handle)
	return {
		"category_rows": webshop_category_pages.get_rows(tree),
		"category_all_url": listing.get_url(category=None, subcategory=None, page=None),
		"category_crumbs": [{"label": node["label"], "url": node["url"]} for node in trail],
		"category_children": children,
	}


def add_category_links(listing, nodes, selected):
	for node in nodes:
		node["url"] = listing.get_url(category=node["value"], subcategory=None, page=None)
		node["selected"] = node["value"] == selected
		add_category_links(listing, node["children"], selected)


# A tick of Commera Settings that a site may not have yet.
def is_set(fieldname) -> bool:
	return bool(cint(frappe.db.get_single_value("Commera Settings", fieldname, cache=True)))


# The second-hand page is this list narrowed to the second-hand products.
def is_asked_second_hand(form) -> bool:
	if form.get("condition") == USED:
		return True
	return bool(getattr(frappe.local, "request", None)) and get_route_path().strip("/") == OCCASIONS_PATH


# The address names the stock choice only where it differs from what the list opens on.
def get_stock_param(listing):
	if listing.selected.in_stock == listing.in_stock_by_default:
		return None
	return "1" if listing.selected.in_stock else "0"
