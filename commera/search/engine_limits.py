# //// Neoffice — added file (no upstream equivalent): what the search index does not know, so the list from the database answers.
"""The index holds the whole catalogue at each market's public prices, read for one shop by shown_here.py. It knows neither the
prices of a shop or a buyer, nor the codes, the stock, the tags, the condition, the Pricing Rules and the merchant's own filters."""

from commera import guest_gates, neo_utils, shop
from commera.localization.market_prices import MarketPrices
from commera.search.engine_cache import get_search_engine
from commera.search.references import referenced_products
from commera.search.shown_here import ShownHere
from commera.webshop_catalog import (
	custom_facets,
	occasions,
	promotion,
	shown_prices,
	stock_filter,
	tag_facet,
)

FILTERS_OF_THE_LIST = (stock_filter, tag_facet, occasions, promotion, custom_facets)


def index_knows(term: str) -> bool:
	"""Whether the index can find `term` for this request's shop. A code typed whole is found by references.py."""
	if shop.get_price_list() or referenced_products(term):
		return False
	# A search server answers for the whole catalogue: it cannot leave out what a shop does not sell.
	return isinstance(get_search_engine(), ShownHere) or shop.get_listing_scope() is None


def index_can_list(term: str) -> bool:
	"""Whether the index can serve the grid too, which it sorts and filters by the public prices."""
	return not MarketPrices.current().personal and index_knows(term)


def suggest(names: list[str]) -> list[dict]:
	"""The cards of the suggested products `names`, in that order, at the prices of the buyer who types."""
	if MarketPrices.current().personal or shown_prices.are_changed():
		from commera.loyalty.recommendations import get_cards_in_order

		return get_cards_in_order(names) if names else []
	from commera.search.query import build_product_cards

	return build_product_cards(names)


def asks_for_the_list(filters: dict | None) -> bool:
	"""Whether one of `filters` can only be read in the database."""
	return neo_utils.FOUND in (filters or {}) or any(asked.is_asked(filters) for asked in FILTERS_OF_THE_LIST)


def match_first(filters: dict | None, sort: str) -> tuple[dict | None, str]:
	"""(`filters` with the pages the index finds for the text, `sort`). A list sorted or bounded by price comes from the database where
	a rule of the ERP changes a price, and the words typed must still match as the index reads them, mistyped ones too."""
	from commera.search import query

	if not (filters and filters.get("search")) or asks_for_the_list(filters):
		return filters, sort
	priced = sort in guest_gates.PRICE_SORTS or any(filters.get(key) for key in guest_gates.PRICE_FILTERS)
	if not (priced and shown_prices.are_changed()):
		return filters, sort
	found = query.get_matched_products({"search": filters["search"]})
	# As many as the index gives: there may be more, so the words are looked for in the database.
	if found is None or len(found) >= query.MAX_MATCHED_PRODUCTS:
		return filters, sort
	return {**filters, neo_utils.FOUND: found}, sort
