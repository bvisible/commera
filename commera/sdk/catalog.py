import frappe
from frappe import _
from frappe.utils import create_batch
from frappe.utils.data import cint, cstr, flt, sha256_hash
from frappe.utils.html_utils import sanitize_html

from commera import guest_gates, shop  # //// Neoffice — see get_variant and get_facets
from commera.catalog.base_prices import memoize_public_rates
from commera.catalog.collection_products import (
	get_first_collections,
	get_subcategory_collections,
	product_in_collection,
)
from commera.catalog.grid import (
	get_product_list,
	get_product_list_with_total,
	get_total_product_count,
)
from commera.catalog.option_filters import (
	get_option_facets,
	has_shopper_filters,
	keep_empty_values,
	without_shopper_filters,
)
from commera.catalog.option_rules import (
	DEFAULT_OPTION_ATTRIBUTE,
	DEFAULT_OPTION_VALUE,
	DEFAULT_SIZE_VALUE,
	SIZE_ATTRIBUTE,
	sort_by_size_order,
)
from commera.catalog.product_page import get_product_detail
from commera.catalog.recommendations import get_recommended_products
from commera.catalog.stock import get_available_stocks, get_quantity_available
from commera.catalog.swatches import get_swatch_map
from commera.catalog.variants import get_listed_items
from commera.localization import get_localization, theme_content, translate  # //// Neoffice — theme texts
from commera.localization.market_prices import MarketPrices
from commera.neo_utils import finite_price  # //// Neoffice
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE, get_ecommerce_warehouse
from commera.sdk import neo_catalog  # //// Neoffice — see get_product
from commera.sdk.types import (
	CatalogItem,
	Collection,
	FacetValue,
	PriceFacet,
	Product,
	ProductCard,
	ProductOption,
	ProductPage,
	SearchResults,
	Typeahead,
)

# //// Neoffice — get_price_range is read with the discount tranches, see get_price_facet.
from commera.search import engine_limits  # //// Neoffice — see list_products
from commera.search.facets import get_listing_facet_counts
from commera.search.record_builder import sizes_for_variants
from commera.search.typeahead import get_typeahead as get_search_typeahead
from commera.storefront.shop_data import translate_categories
from commera.webshop_catalog import (
	category_pages as webshop_category_pages,  # //// Neoffice — see list_products
)
from commera.webshop_catalog import (
	category_texts as webshop_category_texts,  # //// Neoffice — see get_collection_shapes
)
from commera.webshop_catalog import (
	closed_categories,  # //// Neoffice — see list_collections
	custom_facets,  # //// Neoffice — see list_products
	discount_facet,  # //// Neoffice — see list_products
	sources,  # //// Neoffice — the store and the supplier stock
)
from commera.webshop_catalog import condition as webshop_condition  # //// Neoffice — see get_product
from commera.webshop_catalog import content as webshop_content  # //// Neoffice — see get_product
from commera.webshop_catalog import listing as webshop_listing  # //// Neoffice — see get_collection
from commera.webshop_catalog import occasions as webshop_occasions  # //// Neoffice — see list_products
from commera.webshop_catalog import promotion as webshop_promotion  # //// Neoffice — see get_product_cards
from commera.webshop_catalog import storefront as webshop_storefront  # //// Neoffice — see get_variant
from commera.webshop_catalog import tag_facet as webshop_tag_facet  # //// Neoffice — see list_products
from commera.webshop_catalog import trust as webshop_trust  # //// Neoffice — see get_product

# //// Neoffice — upstream names no unit for what is kept and sold in the same one, a night or a day
from commera.webshop_catalog.quantities import get_shown_units as get_sales_units

__all__ = [
	"SORT_KEYS",
	"get_collection",
	"get_items",
	"get_listing_collection",
	"get_product",
	"get_product_cards_for",
	"get_recommendations",
	"get_subcollection",
	"get_typeahead",
	"list_brands",
	"list_collections",
	"list_products",
	"search",
]

SORT_KEYS = ("default", "price_low", "price_high", "name", "new_arrival", "discount")
MAX_PAGE_SIZE = 48
FACETS_CACHE_PREFIX = "commera:storefront_facets:"
FACETS_CACHE_SECONDS = 5 * 60
PRODUCT_DOCTYPE = "Style Attribute Variant"
PRODUCT_CONTENT_FIELDS = ("display_name", "description", "meta_title", "meta_description")
COLLECTION_FILTERS = {"enabled": 1, "route_slug": ("is", "set")}
COLLECTION_FIELDS = [
	"name",
	"route_slug",
	"title",
	"og_image",
	"meta_title",
	"meta_description",
	"noindex",
	"modified",
]


def get_items(item_codes: list[str]) -> dict[str, CatalogItem]:
	"""`price` is what a shopper pays in the request's market, None for an item it does not sell.
	`list_price` is the crossed-out price: None unless above `price`. A non-Item code is left out."""
	frappe.has_permission("Item", ptype="read", throw=True)
	items = {}
	for item_code_chunk in create_batch(
		list({cstr(item_code) for item_code in item_codes}), IN_CLAUSE_CHUNK_SIZE
	):
		items.update(read_items(item_code_chunk))
	return items


def read_items(item_codes: list[str]) -> dict[str, CatalogItem]:
	rows = frappe.get_all(
		"Item",
		filters={"name": ["in", item_codes]},
		# //// Neoffice — without upstream's `commera_is_gift_card`: the ERP's Item holds no field of the shop, so
		# //// `is_gift_card` below reads False. Our gift card is commera_loyalty's.
		fields=["name", "item_name", "variant_of"],
	)
	found_codes = [row.name for row in rows]
	if not found_codes:
		return {}

	listed_items = get_listed_items(found_codes)
	prices = MarketPrices.current()
	sale_rates, compare_at_rates = prices.get_shown_rates(found_codes)  # //// Neoffice — see shown_prices.py
	units = get_sales_units(found_codes)
	warehouse = get_ecommerce_warehouse()
	# get_available_stocks reads a missing warehouse as one literally named "website_warehouse".
	stocks = get_available_stocks(found_codes, warehouse) if warehouse else {}

	return {
		row.name: {
			"item_code": row.name,
			"title": row.item_name,
			"product": row.variant_of or row.name,
			"is_listed": row.name in listed_items,
			**get_item_prices(prices, sale_rates.get(row.name), compare_at_rates.get(row.name)),
			"unit": units.get(row.name),
			"currency": prices.currency,
			"available_qty": flt(stocks.get(row.name, {}).get("stock_qty")),
			"unlimited": bool(stocks.get(row.name, {}).get("unlimited")),
			"is_gift_card": bool(cint(row.commera_is_gift_card)),
		}
		for row in rows
	}


def get_item_prices(prices: MarketPrices, sale: float | None, compare_at: float | None) -> dict:
	# An item on neither list has no price, in the primary market too.
	price = None if sale is None and compare_at is None else prices.price(sale, compare_at)
	# //// Neoffice — a visitor of a shop that hides its prices gets none (guest_gates.py).
	if guest_gates.hides_prices():
		return {"price": None, "list_price": None}
	return {"price": price, "list_price": prices.compare_at(price, compare_at)}


# Shopper reads: published products only, the same for every caller, so they need no permission.


def list_products(
	collection: str | None = None,
	query: str | None = None,
	brands: list[str] | None = None,
	colors: list[str] | None = None,
	sizes: list[str] | None = None,
	min_price: float | None = None,
	max_price: float | None = None,
	on_sale: bool = False,
	sort: str = "default",
	page: int = 1,
	page_size: int = 24,
	subcategories: list[str] | None = None,
	options: dict[str, list[str]] | None = None,
	in_stock: bool = False,  # //// Neoffice — the "In stock" filter (webshop_catalog/stock_filter.py)
	tags: list[str] | None = None,  # //// Neoffice — the tags filter (webshop_catalog/tag_facet.py)
	condition: str | None = None,  # //// Neoffice — the second-hand filter (webshop_catalog/occasions.py)
	min_discount: int | None = None,  # //// Neoffice — a discount tranche (webshop_catalog/discount_facet.py)
	# //// Neoffice — the merchant's own filters (webshop_catalog/custom_facets.py)
	fields: dict[str, list[str]] | None = None,
	*,
	include_facets: bool = True,
) -> ProductPage:
	"""One page of published products, as the storefront grid lists them, with the facets of the whole
	result. `collection` is a collection handle; an unknown one raises DoesNotExistError."""
	if sort not in SORT_KEYS:
		frappe.throw(_("Sort must be one of {0}.").format(", ".join(SORT_KEYS)))
	page, page_size = max(cint(page), 1), min(max(cint(page_size), 1), MAX_PAGE_SIZE)
	# //// Neoffice — "cheapest first", "under 20" and "on sale" tell a price as well as a label does: a visitor of a
	# //// shop that hides its prices gets none of them (guest_gates.py).
	if guest_gates.hides_prices():
		min_price, max_price, on_sale, min_discount = None, None, False, None
		sort = "default" if sort in guest_gates.PRICE_SORTS else sort
	# //// Neoffice — a discount tranche (webshop_catalog/discount_facet.py)
	tranche = discount_facet.asked_percent({"min_discount": min_discount})
	chosen = custom_facets.get_asked({"fields": fields or {}})  # //// Neoffice — the merchant's own filters
	filters = {
		"subcategory_collections": get_subcategory_collections(list(subcategories or [])),
		"search": cstr(query).strip(),
		"brands": list(brands or []),
		"colors": list(colors or []),
		"sizes": list(sizes or []),
		"options": dict(options or {}),
		"has_discount": bool(on_sale),
		**({"in_stock": True} if in_stock else {}),  # //// Neoffice
		**({"tags": list(tags)} if tags else {}),  # //// Neoffice — the tags filter
		**({"condition": cstr(condition)} if condition else {}),  # //// Neoffice — the second-hand filter
		**({"min_discount": tranche} if tranche else {}),  # //// Neoffice — a discount tranche
		**({"fields": chosen} if chosen else {}),  # //// Neoffice — the merchant's own filters
		"category": "",
		**(get_collection_filters(collection) if collection else {}),
		# //// Neoffice — a bound that is not a finite number is no bound (utils.finite_price).
		**({"min_price": low} if (low := finite_price(min_price)) is not None else {}),
		**({"max_price": high} if (high := finite_price(max_price)) is not None else {}),
	}

	filters, sort = engine_limits.match_first(filters, sort)  # //// Neoffice — the index sorts by the lists
	with memoize_public_rates():
		cards, total = get_product_list_with_total(
			filters=filters, page=page, page_length=page_size, sort_by=sort, include_total=include_facets
		)
		if include_facets and total is None:
			if page == 1 and len(cards) < page_size:
				total = len(cards)
			else:
				total = get_total_product_count(filters=filters)
		products = get_product_cards(cards)
		return {
			"products": products,
			"total": len(products) if total is None else total,
			"page": page,
			"page_size": page_size,
			"facets": {
				**get_facets(filters),
				"price": get_market_price_facet(),
				# //// Neoffice — the category tree with its counts (webshop_catalog/category_pages.py).
				**webshop_category_pages.get_facets(filters),
				# //// Neoffice — the tags of the visible products (webshop_catalog/tag_facet.py).
				**webshop_tag_facet.get_facets(filters),
				# //// Neoffice — the second-hand products (webshop_catalog/occasions.py).
				**webshop_occasions.get_facets(filters),
				# //// Neoffice — the discount tranches (webshop_catalog/discount_facet.py).
				**discount_facet.get_facets(filters),
				# //// Neoffice — and the fields and attributes the merchant chose (custom_facets.py).
				**custom_facets.get_facets(filters),
			}
			if include_facets
			else {},
		}


def search(query: str, page: int = 1, page_size: int = 24, sort: str = "default", **filters) -> SearchResults:
	query = cstr(query).strip()
	if not query:
		page, page_size = max(cint(page), 1), min(max(cint(page_size), 1), MAX_PAGE_SIZE)
		return {
			"query": query,
			"products": [],
			"total": 0,
			"page": page,
			"page_size": page_size,
			"facets": {
				"brands": [],
				"colors": [],
				"sizes": [],
				"options": [],
				"price": get_market_price_facet(),
			},
		}
	return {
		"query": query,
		**list_products(query=query, page=page, page_size=page_size, sort=sort, **filters),
	}


def get_typeahead(query: str, limit: int = 6) -> Typeahead:
	with memoize_public_rates():
		typeahead = get_search_typeahead(query, limit)
		return {
			"query": typeahead["query"],
			"corrected_query": typeahead["corrected_query"],
			"products": get_product_cards(typeahead["products"]),
			"categories": [{"title": link["label"], "url": link["url"]} for link in typeahead["categories"]],
		}


def get_recommendations(handle: str, limit: int = 8) -> list[ProductCard]:
	norm_limit = min(max(cint(limit), 1), MAX_PAGE_SIZE)

	def _compute():
		product_variant = frappe.db.get_value(
			"Style Attribute Variant",
			{"route": cstr(handle), "is_published": 1},
			["item_group", "configurator"],
			as_dict=True,
		)
		if not product_variant:
			return []
		with memoize_public_rates():
			return get_product_cards(get_recommended_products(product_variant, limit=norm_limit))

	# //// Neoffice — prices of this buyer alone, a reseller's or not: computed for them, never cached.
	if not handle or norm_limit > 12 or MarketPrices.current().for_one_buyer:
		return _compute()
	from commera.storefront.cache import CATALOG_READ_DOMAINS, _locale_context, get_epoch_cached

	return get_epoch_cached(
		"recommendations",
		(_locale_context(), cstr(handle), norm_limit),
		CATALOG_READ_DOMAINS,
		_compute,
		ttl=60,
		should_cache=bool,
	)


def get_product_cards_for(item_codes: list[str] | None = None, limit: int = 8) -> list[ProductCard]:
	item_codes = [cstr(code) for code in item_codes or [] if code]
	with memoize_public_rates():
		if not item_codes:
			return get_product_cards(get_product_list(page_length=min(max(cint(limit), 1), MAX_PAGE_SIZE)))
		published_codes = frappe.get_all(
			"Style Attribute Variant", filters={"name": ("in", item_codes), "is_published": 1}, pluck="name"
		)
		if not published_codes:
			return []
		cards_by_name = {
			card["name"]: card
			for card in get_product_list(product_list=published_codes, page_length=len(published_codes))
		}
		return get_product_cards([cards_by_name[code] for code in item_codes if code in cards_by_name])


def list_brands() -> list[dict]:
	brand = frappe.qb.DocType("Brand")
	item = frappe.qb.DocType("Item")
	return (
		frappe.qb.from_(brand)
		.join(item)
		.on(item.brand == brand.name)
		.select(brand.name, brand.image)
		.where(item.disabled == 0)
		.distinct()
		.orderby(brand.name)
		.run(as_dict=True)
	)


def get_facets(filters: dict) -> dict[str, list]:
	def _compute():
		counts_by_facet = get_listing_facet_counts(filters)
		if counts_by_facet.get("brands") is not None and has_shopper_filters(filters):
			page_brands = get_listing_facet_counts(without_shopper_filters(filters))["brands"]
			counts_by_facet["brands"] = keep_empty_values(counts_by_facet["brands"], page_brands)
		return {
			**{key: get_facet_values(counts) for key, counts in counts_by_facet.items()},
			"options": get_option_facets(filters),
		}

	# Free-text search and continuous price bounds have unbounded keys, so skip cache writes.
	if filters.get("search") or "min_price" in filters or "max_price" in filters:
		return _compute()

	# //// Neoffice — several shops: each counts its own catalogue.
	parts = {"filters": filters, "prices": MarketPrices.current().cache_key}
	key = frappe.as_json({**parts, "shop": shop.get_cache_suffix()})
	key_hash = sha256_hash(key)
	if frappe.flags.in_test and not frappe.flags.get("enable_storefront_cache_in_test"):
		cache_key = f"{FACETS_CACHE_PREFIX}{key_hash}"
		facets = frappe.cache.get_value(cache_key)
		if facets is None:
			facets = _compute()
			frappe.cache.set_value(cache_key, facets, expires_in_sec=FACETS_CACHE_SECONDS)
		return facets
	from commera.storefront.cache import get_epoch_cached

	return get_epoch_cached(
		"facets",
		key_hash,
		("catalog", "prices"),
		_compute,
		ttl=FACETS_CACHE_SECONDS,
	)


def get_market_price_facet() -> PriceFacet:
	prices = MarketPrices.current()
	# //// Neoffice — the cheapest and the dearest price are prices (guest_gates.py).
	if guest_gates.hides_prices():
		return {"min": 0.0, "max": 0.0, "currency": prices.currency}
	facet = get_price_facet(prices.sale_price_list, prices.compare_at_price_list)
	return {**facet, "currency": prices.currency}


def get_price_facet(sale_price_list: str | None, compare_at_price_list: str | None = None) -> dict:
	from commera.storefront.cache import get_epoch_cached

	def _compute():
		# //// Neoffice — upstream read the range alone: the same read finds the discount tranches (discount_facet.py).
		card_prices = discount_facet.read_card_prices(sale_price_list, compare_at_price_list)
		return {"min": card_prices["min"], "max": card_prices["max"]}

	return get_epoch_cached(
		"price_facet",
		# //// Neoffice — several shops, and a buyer the ERP's rules name: each has its own range.
		(sale_price_list, compare_at_price_list, shop.get_cache_suffix(), MarketPrices.current().cache_key),
		("catalog", "prices"),
		_compute,
		ttl=FACETS_CACHE_SECONDS,
	)


def get_facet_values(counts: dict[str, int]) -> list[FacetValue]:
	return [{"value": value, "count": count} for value, count in counts.items()]


def get_product(handle: str, size: str | None = None, variant: str | None = None) -> Product | None:
	"""A published product by its route, or None. `variant` (an item code, as `?variant=`) picks
	`selected_variant_id`; the older `size` label still does when no variant is given."""
	detail = get_product_detail(cstr(handle), cstr(size) or None, cstr(variant) or None)
	if not detail:
		return None

	product_variant, item = detail["product_variant"], detail["product"]
	prices = MarketPrices.current()
	variants = get_variants(prices, detail["available_sizes"])
	webshop_condition.add_conditions(variants)  # //// Neoffice
	prices_paid = [variant["price"] for variant in variants if variant["price"] is not None]
	content = get_product_content(product_variant, item)
	title = content["display_name"] or item.item_name
	# //// Neoffice — the Website Item's own texts and the brand's name, in the language of the theme's address.
	page_texts = theme_content.get_page_texts(product_variant.item_style)
	vendor = theme_content.get_labels("Brand", [item.brand]).get(item.brand, item.brand)
	# //// Neoffice — price on request, backorder and page content are added to the product below.
	product = {
		"id": product_variant.name,
		"handle": product_variant.route,
		"title": title,
		"vendor": vendor,  # //// Neoffice — the brand in the theme's language (see above)
		"color": get_option_color(product_variant.attribute_value),
		# //// Neoffice — the long page text of the webshop replaces the item description where there is one.
		"description_html": neo_catalog.clean_html(
			get_long_text(item.name, page_texts) or theme_content.get_item_description(item.name)
		)
		or content["description"],
		"images": detail["images"],
		"collection": get_product_collection(product_variant.configurator),
		"currency": prices.currency,
		# No price for a product the market does not sell.
		"price": min(prices_paid, default=None),
		"unit": get_shared_unit(variant["unit"] for variant in variants),
		"available": any(variant["available"] for variant in variants),
		"is_gift_card": bool(cint(item.get("commera_is_gift_card"))),
		"options": get_options(product_variant, detail["available_sizes"]),
		"variants": variants,
		"selected_variant_id": (detail["selected_item"] or {}).get("item_code"),
		"rating": {
			"average": flt(product_variant.average_rating),
			"count": cint(product_variant.review_count),
		},
		"seo": get_seo(content["meta_title"], title, content["meta_description"], product_variant.noindex),
		"updated_at": str(product_variant.modified),
	}
	# //// Neoffice — price on request and backorder (webshop_catalog/storefront.py).
	product.update(webshop_storefront.get_product_flags(variants))
	# //// Neoffice — short description, specifications, videos, tabs and offers: those that hold something.
	if page_content := neo_catalog.clean_content(webshop_content.get_product_content(item.name)):
		product["content"] = page_content
		if page_content.get("short_description") and page_texts.get("short_description"):
			page_content["short_description"] = page_texts["short_description"]
	# //// Neoffice — a text for each picture and the shop's promises, where the shop has them.
	if image_alts := webshop_content.get_image_alts(product_variant):
		product["image_alts"] = image_alts
	if trust := webshop_trust.get_trust():
		product["trust"] = trust
	return product


def list_collections(menu_only: bool = True) -> list[Collection]:
	if not menu_only:
		# //// Neoffice — the rows are read first: those of a category switched off are left out below.
		rows = frappe.get_all(
			"Commera Collection",
			filters=COLLECTION_FILTERS,
			fields=COLLECTION_FIELDS,
			order_by="title asc",
		)
		# //// Neoffice — a category switched off has no page: its collection is listed nowhere.
		hidden = closed_categories.get_closed_collections()
		return get_collection_shapes([row for row in rows if row.name not in hidden])

	from commera.storefront.shop_data import get_storefront_menu

	tabs = [node["collection"] for node in get_storefront_menu() if node["link_type"] == "Collection"]
	rows = {
		row.name: row
		for row in frappe.get_all(
			"Commera Collection",
			filters={**COLLECTION_FILTERS, "name": ("in", tabs)},
			fields=COLLECTION_FIELDS,
		)
	}
	return get_collection_shapes([rows[name] for name in dict.fromkeys(tabs) if name in rows])


def get_collection(handle: str) -> Collection | None:
	rows = frappe.get_all(
		"Commera Collection",
		filters={**COLLECTION_FILTERS, "route_slug": cstr(handle)},
		fields=COLLECTION_FIELDS,
		limit=1,
	)
	if not rows:
		# //// Neoffice — a parent item group has a page of its own (webshop_catalog/category_pages.py).
		return webshop_category_pages.get_group_page(cstr(handle), get_seo)
	# //// Neoffice — a category switched off has no page, nor has what sits under it.
	if rows[0].name in closed_categories.get_closed_collections():
		return None
	collection = get_collection_shapes(rows)[0]
	# //// Neoffice — the category's slideshow, where it has one.
	collection.update(webshop_listing.get_collection_slides(rows[0].name))
	return collection


def get_subcollection(subcategory: str | None) -> Collection | None:
	subcategory = cstr(subcategory)
	if not subcategory or "," in subcategory:
		return None
	return get_collection(subcategory) or get_collection(
		frappe.db.get_value("Commera Collection", {"enabled": 1, "title": subcategory}, "route_slug") or ""
	)


def get_listing_collection(handle: str | None, product: str) -> Collection | None:
	name = handle and frappe.db.get_value(
		"Commera Collection", {**COLLECTION_FILTERS, "route_slug": cstr(handle)}
	)
	if not name or not product_in_collection(product, [name]):
		return None
	return get_collection(handle)


def get_collection_filters(handle: str) -> dict:
	# //// Neoffice — the page of a category that holds a branch lists the whole branch.
	if branch := webshop_category_pages.get_branch_collections(cstr(handle)):
		return {"category": handle, "category_collections": branch}
	name = frappe.db.get_value("Commera Collection", {**COLLECTION_FILTERS, "route_slug": cstr(handle)})
	if not name:
		frappe.throw(_("Collection {0} not found").format(handle), frappe.DoesNotExistError)
	return {"category": handle, "category_collections": [name]}


def get_collection_shapes(rows: list) -> list[Collection]:
	for row in rows:
		row.label = row.title
	translated = translate_categories(rows)
	# //// Neoffice — the picture and the texts of the category each collection is (webshop_catalog/category_texts.py).
	groups = webshop_category_pages.get_groups_of_collections(rows)
	pages = webshop_category_texts.get_page_texts(list(groups.values()))
	return [
		webshop_category_texts.dress(get_collection_shape(row, fields), pages.get(groups.get(row.name)))
		for row, fields in zip(rows, translated, strict=True)
	]


def get_collection_shape(row, translated: dict) -> Collection:
	return {
		"handle": row.route_slug,
		"title": translated["label"],
		"description": "",
		"image": row.og_image,
		"seo": get_seo(
			translated["meta_title"], translated["label"], translated["meta_description"], row.noindex
		),
		"updated_at": str(row.modified),
	}


def get_seo(meta_title: str | None, title: str, meta_description: str | None, noindex) -> dict:
	# `custom_title` lets a theme keep a set meta title that happens to equal the title.
	return {
		"title": meta_title or title,
		"custom_title": bool(meta_title),
		"description": meta_description or "",
		"noindex": bool(noindex),
	}


def get_product_cards(cards: list[dict]) -> list[ProductCard]:
	from commera.gift_cards.checkout import get_gift_card_item_codes

	item_codes = [size["item_code"] for card in cards for size in card["sizes"]]
	stock = get_available_stocks(item_codes, get_ecommerce_warehouse())
	gift_card_codes = get_gift_card_item_codes(
		[*item_codes, *(card.get("item_style") for card in cards if card.get("item_style"))]
	)
	prices = MarketPrices.current()
	# A size is for sale with both a market price and stock.
	prices_paid = get_prices_paid(prices, item_codes)
	sellable = {code for code in prices_paid if stock.get(code, {}).get("in_stock")}
	units = get_sales_units(item_codes)
	# utils.shape_product_cards titles every grid's cards; only a hand-built card lacks one.
	set_product_titles([card for card in cards if "title" not in card])
	# //// Neoffice — the unpriced products on request, read once: upstream's card had none, ours asked one by one.
	on_request = webshop_storefront.get_on_request_item_codes(
		[size["item_code"] for card in cards if card["effective_price"] is None for size in card["sizes"]]
	)
	product_cards = [
		get_product_card(card, prices_paid, sellable, prices, units, gift_card_codes, on_request)
		for card in cards
	]
	# //// Neoffice — the brand and the item group a card prints, in the language of the theme's address.
	theme_content.localize_cards(product_cards)
	# //// Neoffice — the point of each picture a cropped card keeps, where the merchant set one.
	positions = webshop_listing.get_image_positions([card["name"] for card in cards])
	for product_card in product_cards:
		if product_card["id"] in positions:
			product_card["image_position"] = positions[product_card["id"]]
	# //// Neoffice — the Pricing Rules a visitor gets (webshop_catalog/promotion.py).
	# //// Neoffice — "on sale from 3 pieces" is a price said otherwise: a visitor of a shop that hides them gets none.
	marks = (
		{} if guest_gates.hides_prices() else webshop_promotion.get_marks([card["name"] for card in cards])
	)
	for product_card in product_cards:
		if product_card["id"] in marks:
			product_card["promotion"] = marks[product_card["id"]]
	# //// Neoffice — the state of each product and what one click on its card does (webshop_catalog/card_marks.py, which
	# //// reads the settings of the theme, and these import the SDK).
	from commera.webshop_catalog.card_marks import add_card_marks

	add_card_marks(product_cards, cards, stock, sellable)
	return product_cards


def get_prices_paid(prices: MarketPrices, item_codes: list[str]) -> dict[str, float]:
	"""What a shopper pays per item. An item the market does not price is left out."""
	# //// Neoffice — the price the card shows and the cart charges, the ERP's rules taken off (shown_prices.py)
	sale, compare_at = prices.get_shown_rates(item_codes)
	return {code: prices.price(sale.get(code), compare_at.get(code)) for code in {**sale, **compare_at}}


def has_varying_price(sizes: list[dict], prices_paid: dict[str, float]) -> bool:
	return len({prices_paid[size["item_code"]] for size in sizes if size["item_code"] in prices_paid}) > 1


# //// Neoffice — `on_request`: the items of the list on request, when the caller has read them.
def get_product_card(
	card: dict,
	prices_paid: dict[str, float],
	sellable: set[str],
	prices: MarketPrices,
	units: dict[str, str],
	gift_card_codes: set[str] | None = None,
	on_request: set[str] | None = None,  # //// Neoffice
) -> ProductCard:
	# shape_product_cards leaves no price on a product the market does not sell.
	price = flt(card["effective_price"]) if card["effective_price"] is not None else None
	# default_price is the compare-at rate of the size with the card price: crossed out only above it.
	compare_at = card["default_price"] if cint(card["has_discount"]) else None
	gift_card_codes = gift_card_codes or set()
	is_gift_card = bool(
		cstr(card.get("item_style")) in gift_card_codes
		or any(cstr(size["item_code"]) in gift_card_codes for size in card["sizes"])
	)
	# //// Neoffice — price on request is added to the card below.
	product_card = {
		"id": card["name"],
		"handle": card["route"],
		"title": card["title"],
		"vendor": card["brand"],
		"product_type": card["item_group"],
		"color": get_option_color(card["attribute_value"]),
		"image": card["image"],
		"hover_image": card["hover_image"],
		"currency": prices.currency,
		"price": price,
		# //// Neoffice — a hidden price says nothing of the sizes either (guest_gates.py).
		"price_varies": price is not None and has_varying_price(card["sizes"], prices_paid),
		"compare_at_price": prices.compare_at(price, compare_at),
		"unit": get_shared_unit(units.get(size["item_code"]) for size in card["sizes"]),
		# //// Neoffice — a price hidden from a visitor is not a product the market does not sell.
		"available": (price is not None or guest_gates.hides_prices())
		and any(size["item_code"] in sellable for size in card["sizes"]),
		"is_gift_card": is_gift_card,
		"rating": {"average": flt(card["average_rating"]), "count": cint(card["review_count"])},
		"updated_at": card["modified"],
		# //// Neoffice — `id` names the page: what the item earns and its tax are read from the item (commera_loyalty).
		"item_code": card["sizes"][0]["item_code"] if card["sizes"] else None,
	}
	# //// Neoffice — price on request (webshop_catalog/storefront.py).
	product_card.update(webshop_storefront.get_card_flags(card, price, prices.wholesale, on_request))
	return product_card


# //// Neoffice — the long page text of the webshop, or its translation in the theme's language.
def get_long_text(item_code: str, page_texts: dict) -> str | None:
	"""The webshop's long page text of the item, or its translation when the theme holds one."""
	long_text = webshop_content.get_long_description(item_code)
	return (page_texts.get("description") or long_text) if long_text else None


def get_product_content(product_variant, item) -> dict[str, str]:
	# The product page shows its Item's description, translated as the product's own field.
	source = {**product_variant.as_dict(), "description": item.description}
	content = translate_products([source], PRODUCT_CONTENT_FIELDS)[0]
	# Pages print the description as HTML, so keep its formatting but drop scripts and event handlers.
	content["description"] = sanitize_html(content["description"], always_sanitize=True)
	return content


def translate_products(
	product_variants: list, fields: tuple[str, ...] = ("display_name",)
) -> list[dict[str, str]]:
	"""Product `fields` in the request language. Cards and the product page share it, so titles always match."""
	translated = translate(product_variants, list(fields), get_localization(), doctype=PRODUCT_DOCTYPE)
	shown = [{field: value.value for field, value in values.items()} for values in translated]
	# //// Neoffice — the Website Item's translations of the Neoffice theme, in the language its address names
	# //// (`/de/`). Commera's own table knows no such language: a text the theme lacks stays the one above.
	return theme_content.localize_products(product_variants, shown, fields)


def set_product_titles(rows: list[dict]) -> list[dict]:
	"""Set each product row's `title`: its `display_name` in the request language, else its `item_name`.
	Legacy pages read titles here, so they match the SDK's cards."""
	for row, content in zip(rows, translate_products(rows), strict=True):
		row["title"] = content["display_name"] or row.get("item_name") or ""
	return rows


def get_variants(prices: MarketPrices, sizes: list[dict]) -> list[dict]:
	if sizes and all("sale_rate" in size and "compare_at_rate" in size and "unit" in size for size in sizes):
		return [
			get_variant(prices, size, size["sale_rate"], size["compare_at_rate"], size["unit"])
			for size in sizes
		]
	item_codes = [size["item_code"] for size in sizes]
	sale_rates, compare_at_rates = prices.get_shown_rates(item_codes)  # //// Neoffice — see shown_prices.py
	units = get_sales_units(item_codes)
	return [
		get_variant(
			prices,
			size,
			sale_rates.get(size["item_code"]),
			compare_at_rates.get(size["item_code"]),
			units.get(size["item_code"]),
		)
		for size in sizes
	]


def get_shared_unit(units) -> str | None:
	"""The one unit every size is sold in, else None: a mixed label would mislead."""
	shared = set(units)
	return shared.pop() if len(shared) == 1 else None


def get_variant(
	prices: MarketPrices, size: dict, sale: float | None, compare_at: float | None, unit: str | None
) -> dict:
	# //// Neoffice — a visitor of a shop that hides its prices gets none, and the size stays for sale.
	hidden = guest_gates.hides_prices()
	price = None if hidden else prices.price(sale, compare_at)
	stock = size["stock_detail"]
	# //// Neoffice — price on request and backorder are added to the size below.
	# //// Neoffice — a hidden price leaves no regular price either.
	compare_at_price = None if hidden else prices.compare_at(price, compare_at)
	variant = {
		"id": size["item_code"],
		"title": translate_term(size["size"]),
		"size": size["size"],
		"options": [
			{"name": translate_term(option["name"]), "value": option["value"]}
			for option in size.get("options", [])
		],
		"price": price,
		"compare_at_price": compare_at_price,  # //// Neoffice — hidden
		"unit": unit,
		"available": (price is not None or hidden) and bool(stock.get("in_stock")),  # //// Neoffice — hidden
		"quantity_available": get_quantity_available(stock),
	}
	# //// Neoffice — price on request and backorder (webshop_catalog/storefront.py).
	variant.update(webshop_storefront.get_variant_flags(size["item_code"], price, stock, prices.wholesale))
	# //// Neoffice — the shopper picks where it comes from when the shop holds it in two places
	if choices := sources.get_choices(size["item_code"], bool(stock.get("unlimited"))):
		variant["sources"] = choices
	return variant


def get_option_color(attribute_value: str) -> str | None:
	# A product without colours has the placeholder option "Standard": themes must not print it after the title.
	return None if attribute_value == DEFAULT_OPTION_VALUE else translate_term(attribute_value)


def get_options(product_variant, sizes: list[dict]) -> list[ProductOption]:
	"""The colour axis links sibling products; every other axis picks a variant. Fallback axes stay hidden."""
	options = []
	attribute = (
		frappe.get_cached_value(
			"Style Attribute Configurator", product_variant.configurator, "item_attribute"
		)
		if product_variant.configurator
		else None
	)
	if attribute and attribute != DEFAULT_OPTION_ATTRIBUTE:
		options.append(
			{"name": translate_term(attribute), "values": get_sibling_values(product_variant, sizes)}
		)
	for name, values in get_variant_option_values(product_variant, sizes).items():
		if name == DEFAULT_OPTION_ATTRIBUTE or values == [DEFAULT_SIZE_VALUE]:
			continue
		options.append(
			{
				"name": translate_term(name),
				"values": [{"name": translate_term(value), "value": value} for value in values],
			}
		)
	return options


def get_variant_option_values(product_variant, sizes: list[dict]) -> dict[str, list[str]]:
	options_by_item_code = {size["item_code"]: size["options"] for size in sizes}
	values_by_name = {}
	for row in product_variant.sizes:
		for option in options_by_item_code.get(row.item_code, []):
			values_by_name.setdefault(option["name"], {}).setdefault(option["value"])
	values_by_name = {name: list(values) for name, values in values_by_name.items()}
	if SIZE_ATTRIBUTE in values_by_name:
		values_by_name[SIZE_ATTRIBUTE] = sort_by_size_order(values_by_name[SIZE_ATTRIBUTE])
	return values_by_name


def get_sibling_values(product_variant, current_sizes: list[dict] | None = None) -> list[dict]:
	siblings = frappe.get_all(
		"Style Attribute Variant",
		filters={"configurator": product_variant.configurator, "is_published": 1},
		fields=["name", "route", "attribute_value"],
		order_by="idx asc, attribute_value asc",
	)
	current_stock = (
		{size["item_code"]: size["stock_detail"] for size in current_sizes if "stock_detail" in size}
		if current_sizes
		else {}
	)
	other_names = [s.name for s in siblings if s.name != product_variant.name]
	sizes_by_variant = sizes_for_variants(other_names) if other_names else {}
	if current_sizes is not None:
		sizes_by_variant[product_variant.name] = current_sizes
	else:
		sizes_by_variant.update(sizes_for_variants([product_variant.name]))
	other_codes = [
		size["item_code"]
		for name, sizes in sizes_by_variant.items()
		if name != product_variant.name
		for size in sizes
		if size["item_code"] not in current_stock
	]
	stock = {
		**current_stock,
		**(get_available_stocks(other_codes, get_ecommerce_warehouse()) if other_codes else {}),
	}
	swatches = get_swatch_map()
	return [
		{
			"name": translate_term(sibling.attribute_value),
			"value": sibling.attribute_value,
			"handle": sibling.route,
			"selected": sibling.name == product_variant.name,
			"available": any(
				stock.get(size["item_code"], {}).get("in_stock")
				for size in sizes_by_variant.get(sibling.name, [])
			),
			"swatch": swatches.get(sibling.attribute_value),
		}
		for sibling in siblings
	]


def translate_term(term: str | None) -> str | None:
	# Option names and values are shared terms: one Frappe Translation covers every product.
	return _(term, lang=get_localization().language.code) if term else term


def get_product_collection(product: str | None) -> dict | None:
	collection = get_first_collections([product]).get(product) if product else None
	return {"handle": collection["handle"], "title": collection["title"]} if collection else None
