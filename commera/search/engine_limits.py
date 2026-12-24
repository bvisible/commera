# //// Neoffice — added file (no upstream equivalent): what the search index does not know, so the list from the database answers.
"""The index holds the whole catalogue at each market's public prices. It knows neither the shops that sell a part of it, nor
a buyer's own prices, nor the codes, nor the stock, the tags, the condition, the Pricing Rules and the merchant's own filters."""

from commera import shop
from commera.localization.market_prices import MarketPrices
from commera.search.references import referenced_products
from commera.webshop_catalog import custom_facets, occasions, promotion, stock_filter, tag_facet

FILTERS_OF_THE_LIST = (stock_filter, tag_facet, occasions, promotion, custom_facets)


def index_knows(term: str) -> bool:
	"""Whether the index can find `term` for this request's shop. A code typed whole is found by references.py."""
	return not (shop.narrows_catalog() or referenced_products(term))


def index_can_list(term: str) -> bool:
	"""Whether the index can serve the grid too, which it sorts and filters by the public prices."""
	return not MarketPrices.current().personal and index_knows(term)


def suggest(names: list[str]) -> list[dict]:
	"""The cards of the suggested products `names`, in that order, at the prices of the buyer who types."""
	if MarketPrices.current().personal:
		from commera.loyalty.recommendations import get_cards_in_order

		return get_cards_in_order(names) if names else []
	from commera.search.query import build_product_cards

	return build_product_cards(names)


def asks_for_the_list(filters: dict | None) -> bool:
	"""Whether one of `filters` can only be read in the database."""
	return any(asked.is_asked(filters) for asked in FILTERS_OF_THE_LIST)
