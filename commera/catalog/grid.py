"""The product grid: which products a listing shows, in what order, and the cards it draws."""

import frappe
from frappe.query_builder import Criterion, DocType
from frappe.query_builder.functions import Count
from frappe.utils import cint, cstr
from pypika import Order, Table
from pypika.analytics import Count as WindowCount
from pypika.terms import ExistsCriterion, Field, Star, ValueWrapper

from commera import (  # //// Neoffice — see get_product_list_with_total, shop.py
	guest_gates,
	neo_utils,
	shop,
)
from commera.catalog.card_prices import card_discount_percent
from commera.catalog.collection_products import CATEGORY, variant_in_categories
from commera.catalog.option_filters import sells_options
from commera.localization.content import SHOP_WIDE
from commera.localization.languages import StorefrontLanguages
from commera.localization.market_prices import MarketPrices
from commera.search import query as search_query
from commera.search.engine import CARD_COLUMNS
from commera.search.record_builder import images_for_variants, sizes_for_variants
from commera.search.translations import TITLE_FIELDS, get_search_languages, get_search_markets
from commera.webshop_catalog import (
	custom_facets,  # //// Neoffice — see filtered_products_query
	discount_facet,  # //// Neoffice — see get_product_base_query
	occasions,  # //// Neoffice — see filtered_products_query
	promotion,  # //// Neoffice — see get_product_base_query
	shown_prices,  # //// Neoffice — see set_card_prices
	sold_units,  # //// Neoffice — see filtered_products_query
	stock_filter,  # //// Neoffice — see filtered_products_query
	tag_facet,  # //// Neoffice — see filtered_products_query
)
from commera.webshop_catalog import (
	ranking as webshop_ranking,  # //// Neoffice — see get_product_list_qb_with_total
)

# Grid sorts and filters on the card price: these need the price inside the grid query.
PRICE_SORTS = ("price_low", "price_high", "discount")
PRICE_FILTERS = ("has_discount", "min_price", "max_price", "min_discount")  # //// Neoffice — a tranche


def get_product_list(filters=None, product_list=None, page=1, page_length=30, sort_by="default"):
	"""Storefront product grid: FTS-ranked when a rankable term is searched, frappe.qb otherwise."""
	cards, _total = get_product_list_with_total(
		filters=filters,
		product_list=product_list,
		page=page,
		page_length=page_length,
		sort_by=sort_by,
		include_total=False,
	)
	return cards


def get_product_list_with_total(
	filters=None,
	product_list=None,
	page=1,
	page_length=30,
	sort_by="default",
	*,
	include_total: bool = True,
) -> tuple[list[dict], int | None]:
	"""Return `(cards, total_or_none)` where total is computed via window count on the qb grid."""
	from commera.search.engine_cache import get_search_engine

	# //// Neoffice — no price filter and no price sort for a visitor of a shop that hides its prices.
	filters, sort_by = neo_utils.read_list_filters(filters, sort_by)
	if product_list is not None or search_query.use_qb_fallback(filters):
		return get_product_list_qb_with_total(
			filters, product_list, page, page_length, sort_by, include_total=include_total
		)

	total = None
	if filters.get("options"):
		ranked_names = search_query.get_matched_products(filters, sort_by)
		if ranked_names:
			ranked_names = keep_products_with_options(ranked_names, filters["options"])
			total = len(ranked_names)
			ranked_names = ranked_names[(page - 1) * page_length : page * page_length]
	else:
		ranked_names = search_query.read_or_fall_back(
			lambda: get_search_engine().search_products(filters, page, page_length, sort_by), lambda: None
		)
	if ranked_names is None:
		return get_product_list_qb_with_total(
			filters, product_list, page, page_length, sort_by, include_total=include_total
		)
	if not ranked_names:
		return [], total

	# Hydrate through the qb select for one card shape, then restore rank: frappe.qb orders by name.
	cards_by_name = {
		card["name"]: card
		for card in get_product_list_qb(product_list=ranked_names, page_length=len(ranked_names))
	}
	return [cards_by_name[name] for name in ranked_names if name in cards_by_name], total


def keep_products_with_options(ranked_names: list[str], options: dict) -> list[str]:
	query = filtered_products_query({"options": options}, ranked_names, join_sizes=False, join_item=False)
	matching = set(query.select(DocType("Style Attribute Variant").name).run(pluck=True))
	return [name for name in ranked_names if name in matching]


def get_product_list_qb(filters=None, product_list=None, page=1, page_length=30, sort_by="default"):
	"""Retained frappe.qb product grid — browse, pinned lists, and the Arabic/short-term search fallback."""
	cards, _total = get_product_list_qb_with_total(
		filters, product_list, page, page_length, sort_by, include_total=False
	)
	return cards


def get_product_list_qb_with_total(
	filters=None, product_list=None, page=1, page_length=30, sort_by="default", *, include_total: bool = True
) -> tuple[list[dict], int | None]:
	# //// Neoffice — see get_product_list_with_total.
	filters, sort_by = guest_gates.strip_price_oracles(filters, sort_by)
	# Without a price sort or filter, pick the page first and price only its products.
	priced_in_sql = sort_by in PRICE_SORTS or has_price_filter(filters)
	query = get_product_base_query(
		filters, product_list, with_card_prices=priced_in_sql, join_sizes=False, join_item=True
	)
	style_attribute_variant = DocType("Style Attribute Variant")
	card = Table("card_prices")
	item = DocType("Item")

	query = (
		query.select(
			style_attribute_variant.name,
			style_attribute_variant.route,
			style_attribute_variant.item_style,
			style_attribute_variant.display_name,
			style_attribute_variant.attribute_value,
			style_attribute_variant.attribute_value.as_("color"),
			style_attribute_variant.item_group,
			style_attribute_variant.modified,
			style_attribute_variant.average_rating,
			style_attribute_variant.review_count,
			item.brand,
			item.item_name,
			item.is_stock_item,
		)
		.limit(page_length)
		.offset((page - 1) * page_length)
	)
	if priced_in_sql:
		discount_expr = card_discount_percent(card)
		query = query.select(
			card.effective_price,
			card.default_price,
			card.sale_price,
			discount_expr.as_("discount_percent"),
		)
	if include_total:
		query = query.select(WindowCount(Star()).over().as_("_commera_total_count"))
	if sort_by == "price_low":
		# Put unpriced rows last on both MariaDB and Postgres.
		query = query.orderby(card.effective_price.isnull()).orderby(card.effective_price, order=Order.asc)
	elif sort_by == "price_high":
		query = query.orderby(card.effective_price.isnull()).orderby(card.effective_price, order=Order.desc)
	elif sort_by == "name":
		query = query.orderby(style_attribute_variant.display_name, order=Order.asc)
	elif sort_by == "new_arrival":
		# //// Neoffice — newest is the date the page was made, as on the old shop: a saved page is not new again.
		query = query.orderby(style_attribute_variant.creation, order=Order.desc)
	elif sort_by == "discount":
		query = query.orderby(discount_expr, order=Order.desc)
	# //// Neoffice — in the default order a merchant's ranking comes first (part ranking, off by default).
	elif ranking_column := webshop_ranking.get_order_column(style_attribute_variant):
		query = query.orderby(ranking_column, order=Order.desc)
	# Ties break by name, as in the search engine, so pages never overlap.
	query = query.orderby(style_attribute_variant.name, order=Order.asc)
	cards = query.run(as_dict=True)
	total = None
	if include_total and cards:
		total = cint(cards[0].get("_commera_total_count"))
		for row in cards:
			row.pop("_commera_total_count", None)
	if cards:
		images_by_variant = images_for_variants([row["name"] for row in cards])
		for row in cards:
			imgs = images_by_variant.get(row["name"], {})
			row["image"] = imgs.get("image")
			row["hover_image"] = imgs.get("hover_image")
	if priced_in_sql and shown_prices.are_changed():  # //// Neoffice — see set_card_prices
		cards = set_card_prices(cards)
	shaped = _shape_product_cards(cards if priced_in_sql else set_card_prices(cards), prices_live=True)
	return shaped, total


def set_card_prices(cards):
	"""card_prices_query's columns on `cards`, sharing memoize_public_rates() when active."""
	from commera.catalog.card_prices import card_prices_query, get_card_price, get_discount

	if not cards:
		return cards
	prices = MarketPrices.current()
	# //// Neoffice — where the ERP's rules lower a price, its cents are rounded as the cart rounds them, never by SQL.
	if getattr(frappe.local, "commera_public_rates_cache", None) is not None or shown_prices.are_changed():
		from commera.search.record_builder import sizes_for_variants

		unsized = [card["name"] for card in cards if card.get("sizes") is None]
		sizes_by_variant = sizes_for_variants(unsized) if unsized else {}
		card_sizes = [
			card["sizes"] if card.get("sizes") is not None else sizes_by_variant.get(card["name"], [])
			for card in cards
		]
		item_codes = [size["item_code"] for sizes in card_sizes for size in sizes]
		# //// Neoffice — the price the cart charges (shown_prices.py); upstream reads the lists alone.
		sale_rates, compare_at_rates = prices.get_shown_rates(item_codes) if item_codes else ({}, {})
		for card, sizes in zip(cards, card_sizes, strict=True):
			size_rates = [
				(sale_rates.get(size["item_code"]), compare_at_rates.get(size["item_code"])) for size in sizes
			]
			card.update(get_card_price(size_rates))
		return cards

	rows = card_prices_query(
		prices.sale_price_list,
		prices.compare_at_price_list,
		[card["name"] for card in cards],
		prices.personal,  # //// Neoffice — see size_prices_query
	).run(as_dict=True)
	rows_by_product = {row.parent: row for row in rows}
	for card in cards:
		row = rows_by_product.get(card["name"], {})
		price, default_price = row.get("effective_price"), row.get("default_price")
		card.update(
			effective_price=price,
			sale_price=row.get("sale_price"),
			default_price=default_price,
			**get_discount(price, default_price),
		)
	return cards


def shape_product_cards(cards):
	"""Give every product card the one storefront card shape, whichever grid built it.
	`title` is the product's title in the request language."""
	return _shape_product_cards(cards, prices_live=False)


def _shape_product_cards(cards, *, prices_live: bool = False):
	from commera.sdk.catalog import set_product_titles

	if not cards:
		return cards

	unsized = [card["name"] for card in cards if card.get("sizes") is None]
	sizes_by_variant = sizes_for_variants(unsized) if unsized else {}
	for card in cards:
		if card.get("sizes") is None:
			card["sizes"] = sizes_by_variant.get(card["name"], [])
		if card.get("variant_item_code") is None:
			card["variant_item_code"] = card["sizes"][0]["item_code"] if card["sizes"] else None

	# SQLite index cards keep 0 for unpriced products, so check live prices; qb cards already ran card_prices_query.
	unpriced = (
		set()
		if prices_live
		else MarketPrices.current().get_unavailable(
			[size["item_code"] for card in cards for size in card["sizes"]]
		)
	)

	for card in cards:
		for column in CARD_COLUMNS:
			card.setdefault(column, None)
		card.setdefault("average_rating", None)
		card.setdefault("review_count", None)
		# The index keeps a store price of 0 for a product no size of which is priced today: not for sale.
		if not prices_live and card["sizes"] and all(size["item_code"] in unpriced for size in card["sizes"]):
			card.update(
				effective_price=None, sale_price=None, default_price=None, discount_percent=0, has_discount=0
			)
		if card["has_discount"] is None:
			card["has_discount"] = 1 if card["default_price"] else 0
		# frappe.qb returns a datetime where the index holds a string, and the card is json.dumps'd into HTML.
		card["modified"] = cstr(card["modified"]) if card["modified"] else None
	# //// Neoffice — every grid, the SDK's and the legacy pages', is shaped here: a visitor of a shop that hides
	# //// its prices gets cards without them.
	guest_gates.hide_card_prices(cards)
	return set_product_titles(cards)


def get_total_product_count(filters=None, product_list=None):
	"""Total products for the grid's pagination controls — from SQLite unless frappe.qb owns the grid."""
	from commera.search.engine_cache import get_search_engine

	# //// Neoffice — the count must not tell what a price filter would have left.
	filters, _sort = neo_utils.read_list_filters(filters)
	if product_list is None and not search_query.use_qb_fallback(filters):
		return search_query.read_or_fall_back(
			lambda: get_search_engine().search_count(filters),
			lambda: get_product_count_qb(filters, product_list),
		)
	return get_product_count_qb(filters, product_list)


def get_product_count_qb(filters=None, product_list=None):
	"""Retained frappe.qb total count — used under the frappe.qb fallback and for pinned product lists."""

	query = get_product_base_query(filters, product_list, join_sizes=False, join_item=False)
	query = query.select(Count("*").as_("total_count"))
	result = query.run(as_dict=True)
	return result[0]["total_count"] if result else 0


def has_price_filter(filters) -> bool:
	return bool(filters) and any(filters.get(key) for key in PRICE_FILTERS)


def get_product_base_query(
	filters=None, product_list=None, with_card_prices=False, *, join_sizes=True, join_item=True
):
	"""Products matching `filters`, joined to `card_prices` when asked or when a price filter needs it.
	The card prices aggregate only the products the other filters let through."""
	from commera.catalog.card_prices import card_prices_query

	# //// Neoffice — the one place every grid, count and Builder block reads its filters: no price filter here for a
	# //// visitor of a shop that hides its prices, whoever calls.
	filters, _sort = guest_gates.strip_price_oracles(filters)
	query = filtered_products_query(filters, product_list, join_sizes=join_sizes, join_item=join_item)
	prices = MarketPrices.current()
	priced_only = searches_a_secondary_market(filters, prices)
	if not (with_card_prices or has_price_filter(filters) or priced_only):
		return query

	style_attribute_variant = DocType("Style Attribute Variant")
	candidates = product_list or filtered_products_query(filters, join_sizes=False, join_item=False).select(
		style_attribute_variant.name
	)
	card_prices = card_prices_query(
		prices.sale_price_list,
		prices.compare_at_price_list,
		candidates,
		prices.personal,  # //// Neoffice — see size_prices_query
	).as_("card_prices")
	card, filters = Table("card_prices"), filters or {}
	# One row per product, over all its sizes: a size filter must not change the card price.
	query = query.left_join(card_prices).on(
		Field("parent", table=card_prices) == style_attribute_variant.name
	)
	if priced_only:
		query = query.where(card.effective_price.notnull())
	if filters.get("has_discount"):
		discounted = card.default_price.notnull()
		# //// Neoffice — upstream's "On sale" reads the compare-at price list only: a product a Pricing Rule
		# discounts is on sale too (webshop_catalog/promotion.py).
		discounted = discounted | promotion.variant_is_promoted(style_attribute_variant)
		query = query.where(discounted)
	query = discount_facet.narrow(query, card, filters)  # //// Neoffice — a discount tranche ("20 % or more")
	low, high = neo_utils.read_bounds(filters)  # //// Neoffice
	if low:
		query = query.where(card.effective_price >= low)
	if high:
		query = query.where(card.effective_price <= high)
	return query


def searches_a_secondary_market(filters, prices) -> bool:
	"""A search in a secondary market leaves out what that market cannot price, like the index does.
	Browsing keeps those products, shown unavailable, and so does a search in the primary market."""
	return bool(filters and filters.get("search")) and not prices.uses_store_prices


def filtered_products_query(
	filters=None, product_list=None, *, join_sizes=True, join_item=True, include_unpublished=False
):
	"""Products matching every filter but the price filters. When `join_sizes=False`, sizes are checked via
	EXISTS so Style Attribute Variant stays one row per product (no GROUP BY / temp table)."""
	style_attribute_variant = DocType("Style Attribute Variant")
	color_size_item = DocType("Color Size Item")
	item = DocType("Item")
	needs_item = join_item or bool(filters and (filters.get("brands") or filters.get("search")))

	query = frappe.qb.from_(style_attribute_variant)
	if join_sizes:
		query = query.left_join(color_size_item).on(
			(color_size_item.parent == style_attribute_variant.name)
			& (color_size_item.parenttype == "Style Attribute Variant")
		)
	if needs_item:
		query = query.left_join(item).on(item.name == style_attribute_variant.item_style)
	if product_list:
		query = query.where(style_attribute_variant.name.isin(product_list))
	# A list of names, such as recommendations, must not reveal a product unpublished since.
	if not include_unpublished:
		query = query.where(style_attribute_variant.is_published == 1)
		# //// Neoffice — a used unit is one of a kind: sold, it leaves the lists (webshop_catalog/sold_units.py).
		if (still_there := sold_units.page_is_there(style_attribute_variant)) is not None:
			query = query.where(still_there)
	# //// Neoffice — several shops: the grid, its counts and its search keep to what this shop sells.
	if (condition := shop.page_condition(style_attribute_variant)) is not None:
		query = query.where(condition)

	if filters:
		for key in ("category_collections", "subcategory_collections"):
			if filters.get(key):
				query = query.where(variant_in_categories(style_attribute_variant, filters[key]))
		if filters.get("colors"):
			query = query.where(style_attribute_variant.attribute_value.isin(filters["colors"]))
		if filters.get("sizes"):
			if join_sizes:
				query = query.where(color_size_item.size.isin(filters["sizes"]))
			else:
				size_exists = (
					frappe.qb.from_(color_size_item)
					.select(ValueWrapper(1))
					.where(
						(color_size_item.parent == style_attribute_variant.name)
						& (color_size_item.parenttype == "Style Attribute Variant")
						& color_size_item.size.isin(filters["sizes"])
					)
				)
				query = query.where(ExistsCriterion(size_exists))
		if filters.get("options"):
			query = query.where(sells_options(style_attribute_variant, filters["options"]))
		if filters.get("brands"):
			query = query.where(item.brand.isin(filters["brands"]))
		if filters.get("search"):
			# //// Neoffice — or the pages the index found for it (engine_limits.match_first).
			query = query.where(neo_utils.get_found(filters) or search_condition(filters["search"]))
	# //// Neoffice — the "In stock" filter (webshop_catalog/stock_filter.py).
	if stock_filter.is_asked(filters):
		query = query.where(stock_filter.page_is_in_stock(style_attribute_variant))
	# //// Neoffice — the tags filter (webshop_catalog/tag_facet.py): the pages that carry any chosen tag.
	if tag_facet.is_asked(filters):
		query = query.where(tag_facet.variant_has_tags(style_attribute_variant, filters["tags"]))
	# //// Neoffice — the second-hand filter (webshop_catalog/occasions.py).
	if occasions.is_asked(filters):
		query = query.where(occasions.variant_is_used(style_attribute_variant))
	# //// Neoffice — the fields and attributes the merchant chose to filter on (webshop_catalog/custom_facets.py).
	for key, values in custom_facets.get_asked(filters).items():
		query = query.where(custom_facets.variant_matches(style_attribute_variant, key, values))
	return query


def search_condition(search):
	# //// Neoffice — see search/references.py
	from commera.search.references import referenced_products

	style_attribute_variant = DocType("Style Attribute Variant")
	# //// Neoffice — every word must be found, in any order, as the search index reads a text: upstream matched
	# //// the phrase as typed, so "blue jacket" found no "Jacket in blue" with a filter ticked.
	words = list(dict.fromkeys(cstr(search).split())) or [search]
	condition = Criterion.all([neo_utils.word_condition(word) for word in words])
	if collections := get_searched_collections(search):
		from commera.catalog.collection_products import variant_in_categories

		condition |= variant_in_categories(style_attribute_variant, collections)

	if referenced := referenced_products(search):
		condition |= style_attribute_variant.name.isin(referenced)

	# //// Neoffice — upstream took any term starting with "men", so "menthol" lost every product for
	# //// women. Only the word itself asks for men.
	if search.strip().lower() in ("men", "mens", "men's"):
		exclusion_condition = (~style_attribute_variant.display_name.like("%women%")) & (
			~style_attribute_variant.item_group.like("%women%")
		)
		condition = condition & exclusion_condition
	return condition


def get_searched_collections(search):
	return frappe.get_all(CATEGORY, filters={"enabled": 1, "title": search}, pluck="name")


def translated_title_matches(search):
	"""Products whose title contains `search` in a search language, shop-wide or in the request's
	market (which also overrides the default language), as a subquery. None when no title can match."""
	languages = StorefrontLanguages.load()
	# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
	translation = DocType("Commera Content Translation")
	conditions = [
		(translation.market == market)
		& translation.language.isin([language.code for language in languages.published])
		for market in get_search_markets()
		if market != SHOP_WIDE
	]
	if codes := [language.code for language in get_search_languages(languages)]:
		conditions.append((translation.market == SHOP_WIDE) & translation.language.isin(codes))
	if not conditions:
		return None
	return (
		frappe.qb.from_(translation)
		.select(translation.reference_name)
		.where(
			(translation.reference_doctype == "Style Attribute Variant")
			& (translation.reference_field == TITLE_FIELDS["Style Attribute Variant"])
			& Criterion.any(conditions)
			& neo_utils.holds(translation.translated_value, search)  # //// Neoffice — in every spelling
		)
	)
