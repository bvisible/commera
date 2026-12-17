from math import ceil
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt

from commera import (
	guest_gates,  # //// Neoffice — see get_selected_filters
	seo,
)
from commera.localization import get_route_path  # //// Neoffice — see is_asked_second_hand
from commera.sdk import catalog
from commera.sdk.format import money_html, url
from commera.swatches import get_swatch_map  # //// Neoffice — see get_context
from commera.utils import (  # //// Neoffice — see get_context
	DEFAULT_PAGE_SIZE,
	PAGE_SIZE_OPTIONS,
	finite_price,
	get_page_size,
)
from commera.webshop_catalog import (
	category_pages as webshop_category_pages,  # //// Neoffice — see get_category_menu
)
from commera.webshop_catalog import filter_layout  # //// Neoffice — see get_context
from commera.webshop_catalog import ranking as webshop_ranking  # //// Neoffice — see get_sort_options
from commera.webshop_catalog.listing import (  # //// Neoffice — see get_brand_of_listing, is_asked_second_hand
	OCCASIONS_PATH,
	get_brand_page,
	opens_in_stock,
)
from commera.webshop_catalog.occasions import USED  # //// Neoffice — see is_asked_second_hand

PAGE_SIZE = 24
# //// Neoffice — the values of Webshop Settings' `default_product_sort`, in this list's own keys.
OPENING_SORTS = {
	"new_arrivals": "new_arrival",
	"price_low_to_high": "price_low",
	"price_high_to_low": "price_high",
}
LIST_FILTERS = ("sizes", "colors", "brands")
cacheable_ssr = True
ssr_query_params = frozenset(
	{
		"category",
		"sort_by",
		"page",
		"brands",
		"colors",
		"sizes",
		"has_discount",
	}
)


def get_context(context):
	form = frappe.form_dict
	context.query = cstr(form.get("search")).strip()
	context.collection = catalog.get_collection(form.get("category")) if form.get("category") else None
	# //// Neoffice — the shop may open its lists on what is in stock, and load the next page on scroll.
	context.in_stock_by_default = opens_in_stock()
	context.infinite_scroll = is_set("custom_infinite_scroll")
	# //// Neoffice — where the filters sit: pills on top, a side column, or a drawer (webshop_catalog/filter_layout.py).
	context.filters_layout = filter_layout.get_filters_layout()
	context.filters_layout_flags = filter_layout.get_layout_flags(context.filters_layout)
	context.selected = get_selected_filters(form, context.in_stock_by_default)
	# //// Neoffice — the merchant's products a page (Commera Settings); PAGE_SIZE stays the default.
	chosen_size = get_page_size()
	page_size = PAGE_SIZE if chosen_size == DEFAULT_PAGE_SIZE else chosen_size
	# //// Neoffice — a size asked in the address stays in the list's links: page 2 would repeat products.
	asked_size = cint(form.get("page_size"))
	context.page_size_asked = asked_size if asked_size in PAGE_SIZE_OPTIONS else None
	context.subcategory = cstr(form.get("subcategory"))
	context.subcollection = catalog.get_subcollection(context.subcategory)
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
		"page": max(cint(form.get("page")), 1),
		"page_size": page_size,  # //// Neoffice
	}
	if context.query:
		context.listing = catalog.search(context.query, **arguments)
	else:
		context.listing = catalog.list_products(
			collection=context.collection["handle"] if context.collection else None,
			subcategories=[value for value in context.subcategory.split(",") if value],
			**arguments,
		)

	context.brand_page = get_brand_of_listing(context)  # //// Neoffice
	context.facet_groups = filter_layout.get_facet_groups(context.listing["facets"])  # //// Neoffice
	# //// Neoffice — the filters the merchant shows, in his order, for the pills and the side column.
	context.filter_items = filter_layout.get_filter_items(context.facet_groups)
	context.update(get_category_menu(context))  # //// Neoffice
	if not context.listing["products"] or (form.get("category") and not context.collection):
		context.skip_ssr_cache = True
	context.last_page = ceil(context.listing["total"] / page_size)  # //// Neoffice
	context.page_url = lambda page: get_listing_url(context, page=page)
	context.chips = get_chips(context)
	# //// Neoffice — "reset" shows everything, also what a shop's own stock tick would hide.
	cleared = dict.fromkeys((*LIST_FILTERS, "min", "max", "has_discount", "tags", "condition"))
	context.reset_url = get_listing_url(
		context, **cleared, in_stock="0" if context.in_stock_by_default else None
	)
	# //// Neoffice — the colours of the filter are drawn with their swatch (components/product_grid.html).
	context.swatches = get_swatch_map() if context.listing["facets"].get("colors") else {}
	add_seo(context)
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


def get_selected_filters(form, in_stock_by_default=False):
	# //// Neoffice — a brand whose name holds a comma is one value: the categories page links to it.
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
	# //// Neoffice — the "In stock" filter (webshop_catalog/stock_filter.py).
	asked = cstr(form.get("in_stock"))
	selected.in_stock = asked == "1" or (not asked and in_stock_by_default)
	# //// Neoffice — the tags filter (webshop_catalog/tag_facet.py).
	selected.tags = [tag for tag in cstr(form.get("tags")).split(",") if tag]
	# //// Neoffice — the second-hand filter (webshop_catalog/occasions.py): asked in the address or by /occasions.
	selected.condition = USED if is_asked_second_hand(form) else ""
	# //// Neoffice — the whole value is a brand the shop holds: not split.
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
	# //// Neoffice — the order chosen in Webshop Settings opens the page, as on the old shop.
	chosen = OPENING_SORTS.get(guest_gates.get_setting("default_product_sort"))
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
		"page_size": context.page_size_asked,  # //// Neoffice
		"sort_by": context.selected.sort_by
		if context.selected.sort_by != context.sort_options[0][0]
		else None,
		**overrides,
	}
	if values.get("page") == 1:
		values["page"] = None
	query_string = urlencode({key: value for key, value in values.items() if value not in (None, "")})
	path = url("/products")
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


def add_seo(context):
	if context.query:
		context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Search: {0}").format(context.query))
		return

	title = context.collection["title"] if context.collection else ""
	# //// Neoffice — the second-hand page and the second-hand list carry their own title.
	title = title or (_("Second-hand") if context.selected.condition else "")
	breadcrumbs = [{"label": title or _("Products"), "href": ""}]
	context.seo = seo.build_collection_seo(
		title,
		breadcrumbs,
		total_count=context.listing["total"],
		category_doc=get_seo_overrides(context.collection),
		handle=context.collection["handle"] if context.collection else None,
	)
	context.json_ld = [
		seo.build_collection_json_ld(title, breadcrumbs, context.listing["total"]),
		seo.build_breadcrumb_json_ld(breadcrumbs),
	]


def get_seo_overrides(collection):
	if not collection:
		return None
	# Only a set meta title replaces the "Title | Store" template.
	return {
		"meta_title": collection["seo"]["title"] if collection["seo"]["custom_title"] else None,
		"meta_description": collection["seo"]["description"],
		"noindex": collection["seo"]["noindex"],
	}
