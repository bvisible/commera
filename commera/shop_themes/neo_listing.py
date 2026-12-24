# //// Neoffice — added file (no upstream equivalent)
"""What our product list adds to upstream's (listing.py): the merchant's choices for a list, his own filters, the
stock, the second-hand units, the categories and the brands. Upstream's list calls it, one line at each place."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera import closure, guest_gates, neo_option_filters
from commera.localization import get_route_path
from commera.neo_utils import finite_price
from commera.shop_themes import listing as upstream
from commera.swatches import get_swatch_map
from commera.utils import DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS, get_page_size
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


def set_choices(context, form, page_size):
	"""How the merchant opens his lists, on the context of the page. The products a page, as he chose them."""
	context.in_stock_by_default = opens_in_stock()
	context.infinite_scroll = is_set("custom_infinite_scroll")
	context.filters_layout = filter_layout.get_filters_layout()
	context.filters_layout_flags = filter_layout.get_layout_flags(context.filters_layout)
	# A size asked in the address stays in the list's links: page 2 would repeat products.
	asked_size = cint(form.get("page_size"))
	context.page_size_asked = asked_size if asked_size in PAGE_SIZE_OPTIONS else None
	chosen_size = get_page_size()
	return chosen_size if page_size == upstream.PAGE_SIZE and chosen_size != DEFAULT_PAGE_SIZE else page_size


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


def add_page_parts(context):
	"""What our page shows around the products, once they are read."""
	from commera.account_menu import quick_order_is_offered  # it imports the themes

	facets = context.listing["facets"]
	context.brand_page = get_brand_of_listing(context)
	context.filter_items = neo_option_filters.get_theme_items(facets)
	context.undrawn_filters = neo_option_filters.get_undrawn(context.selected, context.filter_items)
	# A colour of the filters is drawn with its swatch.
	context.swatches = get_swatch_map() if facets.get("options") or facets.get("colors") else {}
	context.update(get_category_menu(context))
	context.quick_order_offered = quick_order_is_offered()


def get_url_params(context) -> dict:
	"""Our filters in the address of the list."""
	return {
		"in_stock": get_stock_param(context),
		"condition": context.selected.condition,
		**{key: ",".join(context.selected[key]) for key in neo_option_filters.get_selected({})},
		"page_size": context.page_size_asked,
	}


def get_reset_params(context) -> dict:
	"""Our filters once "Reset" is clicked: every product, also those a shop's own stock tick would hide."""
	dropped = dict.fromkeys(("condition", *neo_option_filters.get_selected({})))
	return {**dropped, "in_stock": "0" if context.in_stock_by_default else None}


def get_chips(context) -> list[dict]:
	"""A chip for each of our filters that is asked, which drops it."""
	selected, chips = context.selected, []
	if selected.in_stock:
		every = "0" if context.in_stock_by_default else None
		chips.append({"label": _("In stock"), "url": upstream.get_listing_url(context, in_stock=every)})
	if selected.condition:
		chips.append({"label": _("Second-hand"), "url": upstream.get_listing_url(context, condition=None)})
	for key in neo_option_filters.get_selected({}):
		for value in selected[key]:
			others = ",".join(other for other in selected[key] if other != value)
			chips.append(
				{
					"label": neo_option_filters.get_value_label(key, value),
					"url": upstream.get_listing_url(context, **{key: others}),
				}
			)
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
