import frappe

from commera import shop  # //// Neoffice — several shops (shop.py)
from commera.localization.market_prices import MarketPrices
from commera.product_detail import size_sort_key
from commera.search.engine_cache import get_search_engine
from commera.search.http_client import SearchServerError

# //// Neoffice — a code typed whole (see search/references.py)
from commera.search.references import referenced_products
from commera.webshop_catalog import (
	custom_facets,  # //// Neoffice — see use_qb_fallback
	occasions,  # //// Neoffice — see use_qb_fallback
	promotion,  # //// Neoffice — see use_qb_fallback
	stock_filter,  # //// Neoffice — see use_qb_fallback
	tag_facet,  # //// Neoffice — see use_qb_fallback
)


def search_term(filters):
	return ((filters or {}).get("search") or "").strip()


def relevance_sort_available(filters):
	"""True when the active search engine can rank this term and so serve the grid."""
	term = search_term(filters)
	# //// Neoffice — the engine does not know the codes: the grid answers a code typed whole
	if referenced_products(term):
		return False
	# //// Neoffice — several shops: the index holds the whole catalogue at the main site's prices.
	if shop.narrows_catalog():
		return False
	# //// Neoffice — nor does the index hold a buyer's own prices.
	return not MarketPrices.current().personal and get_search_engine().can_rank(term)


def use_qb_fallback(filters):
	"""True when the retained frappe.qb grid must serve this request instead of the search engine."""
	# //// Neoffice — the index holds no stock, no tags and no Pricing Rules: the grid answers the "In stock",
	# tags, second-hand and "On sale" filters (the last one only while the rules count).
	return (
		stock_filter.is_asked(filters)
		or tag_facet.is_asked(filters)
		or occasions.is_asked(filters)
		or promotion.is_asked(filters)  # //// Neoffice — the "On sale" filter counts the Pricing Rules
		# //// Neoffice — the fields the merchant filters on are no field of the index
		or custom_facets.is_asked(filters)
		or not relevance_sort_available(filters)
	)


def read_or_fall_back(read, fall_back):
	"""Serve `read()` from the engine, or `fall_back()` from frappe.qb when the search server fails.
	The cached readiness lets the first request of an outage reach the server, so it must not raise."""
	try:
		return read()
	except SearchServerError as error:
		frappe.logger("commera.search").warning(str(error))
		get_search_engine().mark_unavailable()
		return fall_back()


def build_product_cards(product_names):
	"""Product cards from the index, in rank order, priced in the request's market."""
	from commera.utils import shape_product_cards

	if not product_names:
		return []
	return shape_product_cards(get_search_engine().hydrate_cards(product_names))


def listing_facets(selected_filters):
	"""Sidebar brand/color/size value-lists from the search engine, or None when frappe.qb owns the grid."""
	counts = listing_facet_counts(selected_filters)
	return {key: list(values) for key, values in counts.items()} if counts is not None else None


def listing_facet_counts(selected_filters):
	"""Brand/color/size product counts from the search engine, or None when frappe.qb owns the grid."""
	if use_qb_fallback(selected_filters):
		return None

	facets = read_or_fall_back(lambda: get_search_engine().facet_counts(selected_filters), lambda: None)
	if facets is None:
		return None

	sizes = facets.get("size") or {}
	return {
		"brands": facets.get("brand") or {},
		"colors": facets.get("color") or {},
		"sizes": {size: sizes[size] for size in sorted(sizes, key=size_sort_key)},
	}
