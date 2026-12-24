from math import ceil
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils.data import cint, cstr  # //// Neoffice — no flt: the price bounds are read by finite_price

from commera import guest_gates  # //// Neoffice — see get_selected_filters, get_sort_options
from commera.localization import get_route_path  # //// Neoffice — see is_asked_second_hand
from commera.sdk import catalog
from commera.sdk.format import money_html, url
from commera.swatches import get_swatch_map  # //// Neoffice — see populate_listing_context
from commera.utils import (  # //// Neoffice — see populate_listing_context, get_selected_filters
	DEFAULT_PAGE_SIZE,
	PAGE_SIZE_OPTIONS,
	finite_price,
	get_page_size,
)
from commera.webshop_catalog import (
	category_pages as webshop_category_pages,  # //// Neoffice — see get_category_menu
)
from commera.webshop_catalog import (
	custom_facets,  # //// Neoffice — see get_selected_filters
	discount_facet,  # //// Neoffice — see get_selected_filters
	filter_layout,  # //// Neoffice — see populate_listing_context
)
from commera.webshop_catalog import ranking as webshop_ranking  # //// Neoffice — see get_sort_options
from commera.webshop_catalog.listing import (  # //// Neoffice — see get_brand_of_listing, is_asked_second_hand
	OCCASIONS_PATH,
	get_brand_page,
	opens_in_stock,
)
from commera.webshop_catalog.occasions import USED  # //// Neoffice — see is_asked_second_hand

PAGE_SIZE = 24
# //// Neoffice — the words of Commera Settings' `custom_default_sort` (the old shop's `default_product_sort`), in this
# //// list's own keys.
OPENING_SORTS = {
	"New arrivals": "new_arrival",
	"Price, low to high": "price_low",
	"Price, high to low": "price_high",
}
LIST_FILTERS = ("sizes", "colors", "brands")
LISTING_SSR_QUERY_PARAMS = frozenset(
	{
		"sort_by",
		"page",
		"brands",
		"colors",
		"sizes",
		"has_discount",
	}
)
COLLECTION_SSR_QUERY_PARAMS = LISTING_SSR_QUERY_PARAMS | frozenset({"category"})


def populate_listing_context(
	context,
	*,
	base_path="/products",
	allow_search=True,
	allow_collection=True,
	page_size=PAGE_SIZE,
):
	form = frappe.form_dict
	context.listing_base_path = base_path
	context.listing_path = url(base_path)
	context.query = cstr(form.get("search")).strip() if allow_search else ""
	context.collection = (
		catalog.get_collection(form.get("category")) if (allow_collection and form.get("category")) else None
	)
	# //// Neoffice — the shop may open its lists on what is in stock, and load the next page on scroll.
	context.in_stock_by_default = opens_in_stock()
	context.infinite_scroll = is_set("custom_infinite_scroll")
	# //// Neoffice — where the filters sit: pills on top, a side column, or a drawer (webshop_catalog/filter_layout.py).
	context.filters_layout = filter_layout.get_filters_layout()
	context.filters_layout_flags = filter_layout.get_layout_flags(context.filters_layout)
	context.selected = get_selected_filters(form, context.in_stock_by_default)
	# //// Neoffice — the merchant's products a page (Commera Settings); the page size given stays the default.
	chosen_size = get_page_size()
	if page_size == PAGE_SIZE and chosen_size != DEFAULT_PAGE_SIZE:
		page_size = chosen_size
	# //// Neoffice — a size asked in the address stays in the list's links: page 2 would repeat products.
	asked_size = cint(form.get("page_size"))
	context.page_size_asked = asked_size if asked_size in PAGE_SIZE_OPTIONS else None
	context.subcategory = cstr(form.get("subcategory")) if allow_collection else ""
	context.subcollection = catalog.get_subcollection(context.subcategory) if allow_collection else None
	context.sort_options = get_sort_options(bool(context.query))
	sort = (
		form.get("sort_by")
		if form.get("sort_by") in dict(context.sort_options)
		else context.sort_options[0][0]
	)
	context.selected.sort_by = sort

	arguments = {
		"brands": context.selected.brands,
		"colors": context.selected.colors,
		"sizes": context.selected.sizes,
		"min_price": context.selected.min,
		"max_price": context.selected.max,
		"on_sale": context.selected.has_discount,
		"sort": sort,
		"in_stock": context.selected.in_stock,  # //// Neoffice
		"tags": context.selected.tags,  # //// Neoffice — the tags filter (tag_facet.py)
		"condition": context.selected.condition,  # //// Neoffice — the second-hand filter (occasions.py)
		# //// Neoffice — a discount tranche (discount_facet.py): of the ones ticked, the widest.
		"min_discount": discount_facet.get_widest_percent(context.selected.min_discount) or None,
		# //// Neoffice — the fields and attributes the merchant chose to filter on (custom_facets.py).
		"fields": {key: context.selected[key] for key in custom_facets.get_keys()},
		"page": max(cint(form.get("page")), 1),
		"page_size": page_size,
	}
	if context.query:
		context.listing = catalog.search(context.query, **arguments)
	else:
		collection_handle = context.collection["handle"] if context.collection else None
		subcategories = [value for value in context.subcategory.split(",") if value]
		context.listing = _load_listing_page(collection_handle, subcategories, arguments)

	context.brand_page = get_brand_of_listing(context)  # //// Neoffice
	context.facet_groups = filter_layout.get_facet_groups(context.listing["facets"])  # //// Neoffice
	# //// Neoffice — the filters the merchant shows, in his order, for the pills and the side column.
	context.filter_items = filter_layout.get_filter_items(context.facet_groups)
	context.update(get_category_menu(context))  # //// Neoffice
	if not context.listing["products"] or (
		allow_collection and form.get("category") and not context.collection
	):
		context.skip_ssr_cache = True
	context.last_page = ceil(context.listing["total"] / page_size)
	context.page_url = lambda page: get_listing_url(context, page=page)
	context.chips = get_chips(context)
	# //// Neoffice — "reset" shows everything, also what a shop's own stock tick would hide.
	cleared = dict.fromkeys(
		(
			*LIST_FILTERS,
			"min",
			"max",
			"has_discount",
			"tags",
			"condition",
			"min_discount",
			*custom_facets.get_keys(),
		)
	)
	# //// Neoffice — `in_stock`: "Reset" shows every product where the shop opens its list on what is in stock.
	context.reset_url = get_listing_url(
		context, **cleared, in_stock="0" if context.in_stock_by_default else None
	)
	# //// Neoffice — the colours of the filter are drawn with their swatch (components/product_grid.html).
	context.swatches = get_swatch_map() if context.listing["facets"].get("colors") else {}
	# //// Neoffice — the way to the quick order, beside the count of products (account_menu.py imports the themes).
	from commera.account_menu import quick_order_is_offered

	context.quick_order_offered = quick_order_is_offered()
	return context


# //// Neoffice — a listing narrowed to one brand and nothing else is that brand's page.
def get_brand_of_listing(context):
	brands = context.selected.brands
	if len(brands) != 1 or context.query or context.collection or context.subcategory:
		return None
	return get_brand_page(brands[0])


# //// Neoffice — the category tree of the list, with what a visitor finds in each category
# (webshop_catalog/category_pages.py). Empty on a text search.
def get_category_menu(context):
	tree = context.listing["facets"].get("categories") or []
	handle = context.collection["handle"] if context.collection else ""
	add_category_links(context, tree, handle)
	trail, children = webshop_category_pages.get_trail_and_children(tree, handle)
	return {
		"category_rows": webshop_category_pages.get_rows(tree),
		"category_all_url": get_listing_url(context, category=None, subcategory=None, page=None),
		"category_crumbs": [{"label": node["label"], "url": node["url"]} for node in trail],
		"category_children": children,
	}


def add_category_links(context, nodes, selected):
	for node in nodes:
		node["url"] = get_listing_url(context, category=node["value"], subcategory=None, page=None)
		node["selected"] = node["value"] == selected
		add_category_links(context, node["children"], selected)


# //// Neoffice — a tick of Commera Settings that a site may not have yet.
def is_set(fieldname) -> bool:
	return bool(cint(frappe.db.get_single_value("Commera Settings", fieldname, cache=True)))


def _load_listing_page(collection_handle: str | None, subcategories: list[str], arguments: dict) -> dict:
	def _compute():
		return catalog.list_products(
			collection=collection_handle,
			subcategories=subcategories,
			**arguments,
		)

	from commera.localization.market_prices import MarketPrices
	from commera.storefront_cache import (
		ALLOWED_CACHED_PAGE_SIZES,
		CATALOG_READ_DOMAINS,
		MAX_CACHED_PAGE,
		_locale_context,
		get_epoch_cached,
	)

	page = arguments["page"]
	page_size = arguments["page_size"]
	if (
		arguments["min_price"] is not None
		or arguments["max_price"] is not None
		or page < 1
		or page > MAX_CACHED_PAGE
		or page_size not in ALLOWED_CACHED_PAGE_SIZES
		# //// Neoffice — prices of this buyer alone, a reseller's or not: computed for them, never cached.
		or MarketPrices.current().personal
	):
		return _compute()

	key_parts = (
		_locale_context(),
		collection_handle,
		tuple(subcategories),
		tuple(arguments["brands"]),
		tuple(arguments["colors"]),
		tuple(arguments["sizes"]),
		bool(arguments["on_sale"]),
		arguments["sort"],
		# //// Neoffice — three more filters of the list: a page cached for one is not another's.
		bool(arguments["in_stock"]),
		tuple(arguments["tags"]),
		arguments["condition"] or "",
		# //// Neoffice — and the tranche and the merchant's own filters
		arguments["min_discount"] or 0,
		tuple((key, tuple(values)) for key, values in sorted(arguments["fields"].items()) if values),
		page,
		page_size,
	)
	return get_epoch_cached(
		"listing_page",
		key_parts,
		CATALOG_READ_DOMAINS,
		_compute,
		ttl=60,
		should_cache=lambda result: bool(result["products"]),
	)


def get_selected_filters(form, in_stock_by_default=False):  # //// Neoffice — in_stock_by_default
	selected = frappe._dict(
		{key: [value for value in cstr(form.get(key)).split(",") if value] for key in LIST_FILTERS},
		# //// Neoffice — "inf" or "nan" typed in the address is no bound (utils.finite_price).
		min=finite_price(form.get("min")),
		max=finite_price(form.get("max")),
		has_discount=form.get("has_discount") == "1",
	)
	# //// Neoffice — a visitor of a shop that hides its prices has no price in the address either (guest_gates.py).
	if guest_gates.hides_prices():
		selected.min = selected.max = None
		selected.has_discount = False
		selected.min_discount = []  # //// Neoffice — a tranche tells a price as "On sale" does
	# //// Neoffice — the "In stock" filter (webshop_catalog/stock_filter.py).
	asked = cstr(form.get("in_stock"))
	selected.in_stock = asked == "1" or (not asked and in_stock_by_default)
	# //// Neoffice — the tags filter (webshop_catalog/tag_facet.py).
	selected.tags = [tag for tag in cstr(form.get("tags")).split(",") if tag]
	# //// Neoffice — a discount tranche (webshop_catalog/discount_facet.py); a shop that hides its prices has none.
	if "min_discount" not in selected:
		selected.min_discount = discount_facet.get_asked_values(cstr(form.get("min_discount")).split(","))
	# //// Neoffice — the fields and attributes the merchant chose (custom_facets.py): one list per filter.
	for key in custom_facets.get_keys():
		selected[key] = [value for value in cstr(form.get(key)).split(",") if value]
	# //// Neoffice — the second-hand filter (webshop_catalog/occasions.py): asked in the address or by /occasions.
	selected.condition = USED if is_asked_second_hand(form) else ""
	# //// Neoffice — a brand whose name holds a comma is one value: the categories page links to it. The whole
	# value is a brand the shop holds: not split.
	brands = cstr(form.get("brands"))
	if "," in brands and frappe.db.exists("Brand", brands):
		selected.brands = [brands]
	return selected


# //// Neoffice — the second-hand page is this list narrowed to the second-hand products.
def is_asked_second_hand(form) -> bool:
	if form.get("condition") == USED:
		return True
	return bool(getattr(frappe.local, "request", None)) and get_route_path().strip("/") == OCCASIONS_PATH


def get_sort_options(is_search):
	options = [
		("new_arrival", _("Newest")),
		("price_low", _("Price, low to high")),
		("price_high", _("Price, high to low")),
		("discount", _("Biggest discount")),
		("name", _("Name")),
	]
	# //// Neoffice — no price sort for a visitor of a shop that hides its prices (guest_gates.py).
	if guest_gates.hides_prices():
		options = [option for option in options if option[0] not in guest_gates.PRICE_SORTS]
	if is_search:
		return [("default", _("Relevance")), *options]
	# //// Neoffice — the ranked order is offered, and opens the page, once a published page has a ranking.
	if webshop_ranking.is_in_use():
		options = [("default", _("Recommended")), *options]
	# //// Neoffice — the order chosen in Commera Settings opens the page, as on the old shop.
	chosen = OPENING_SORTS.get(guest_gates.get_rule("custom_default_sort"))
	return sorted(options, key=lambda option: option[0] != chosen)


def get_listing_url(context, **overrides):
	values = {
		"search": context.query,
		"category": context.collection["handle"] if context.collection else None,
		"subcategory": context.subcategory,
		**{key: ",".join(context.selected[key]) for key in LIST_FILTERS},
		"min": context.selected.min,
		"max": context.selected.max,
		"has_discount": "1" if context.selected.has_discount else None,
		"in_stock": get_stock_param(context),  # //// Neoffice
		"tags": ",".join(context.selected.tags),  # //// Neoffice
		"condition": context.selected.condition,  # //// Neoffice
		"min_discount": ",".join(context.selected.min_discount),  # //// Neoffice — a discount tranche
		**{key: ",".join(context.selected[key]) for key in custom_facets.get_keys()},  # //// Neoffice
		"page_size": context.page_size_asked,  # //// Neoffice
		"sort_by": context.selected.sort_by
		if context.selected.sort_by != context.sort_options[0][0]
		else None,
		**overrides,
	}
	if values.get("page") == 1:
		values["page"] = None
	query_string = urlencode({key: value for key, value in values.items() if value not in (None, "")})
	path = url(context.get("listing_base_path") or "/products")
	return f"{path}?{query_string}" if query_string else path


# //// Neoffice — the address names the stock choice only where it differs from what the list opens on.
def get_stock_param(context):
	if context.selected.in_stock == context.in_stock_by_default:
		return None
	return "1" if context.selected.in_stock else "0"


def get_chips(context):
	chips = [
		{
			"label": value,
			"url": get_listing_url(
				context, **{key: ",".join(other for other in context.selected[key] if other != value)}
			),
		}
		for key in LIST_FILTERS
		for value in context.selected[key]
	]
	if context.selected.min is not None or context.selected.max is not None:
		price_label = get_price_label(context.selected, context.listing["facets"]["price"]["currency"])
		chips.append(
			{
				# The price label is formatter HTML (sign plus a hidden code); other labels are plain text.
				"label": frappe.utils.strip_html(price_label),
				"html": price_label,
				"url": get_listing_url(context, min=None, max=None),
			}
		)
	if context.selected.has_discount:
		chips.append({"label": _("On sale"), "url": get_listing_url(context, has_discount=None)})
	if context.selected.in_stock:  # //// Neoffice
		every = "0" if context.in_stock_by_default else None
		chips.append({"label": _("In stock"), "url": get_listing_url(context, in_stock=every)})
	if context.selected.condition:  # //// Neoffice
		chips.append({"label": _("Second-hand"), "url": get_listing_url(context, condition=None)})
	# //// Neoffice — a value ticked in a filter the merchant chose is a chip that drops it.
	chips += [
		{
			"label": custom_facets.get_label(key, value),
			"url": get_listing_url(
				context, **{key: ",".join(other for other in context.selected[key] if other != value)}
			),
		}
		for key in custom_facets.get_keys()
		for value in context.selected[key]
	]
	# //// Neoffice — a chosen discount tranche is a chip that drops it.
	chips += [
		{
			"label": discount_facet.get_label(percent),
			"url": get_listing_url(
				context,
				min_discount=",".join(other for other in context.selected.min_discount if other != percent),
			),
		}
		for percent in context.selected.min_discount
	]
	# //// Neoffice — a chosen tag is a chip that drops it.
	chips += [
		{
			"label": tag,
			"url": get_listing_url(
				context, tags=",".join(other for other in context.selected.tags if other != tag)
			),
		}
		for tag in context.selected.tags
	]
	return chips


def get_price_label(selected, currency):
	if selected.max is None:
		return frappe.utils.escape_html(_("From {0}")).format(money_html(selected.min, currency))
	if selected.min is None:
		return frappe.utils.escape_html(_("Up to {0}")).format(money_html(selected.max, currency))
	return frappe.utils.escape_html(_("{0} to {1}")).format(
		money_html(selected.min, currency), money_html(selected.max, currency)
	)
