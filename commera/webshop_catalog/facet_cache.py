# //// Neoffice — added file (no upstream equivalent)
"""The cache of a facet of the shop list, kept to the answers a visitor cannot multiply without end."""

from collections.abc import Callable
from typing import Any

from commera.storefront_cache import get_or_compute


def cached_facet(
	namespace: str, filters: dict, domains: tuple[str, ...], compute: Callable[[], Any], ttl: int
) -> Any:
	"""As the list itself (api/storefront/products.py): a price bound is any number a visitor types, so its counts are
	computed each time, and an empty answer (a brand or a size that does not exist) is not kept."""
	if "min_price" in filters or "max_price" in filters:
		return compute()
	from commera.localization.market_prices import (
		MarketPrices,  # imported here: it imports back into utils.py
	)

	return get_or_compute(
		namespace,
		{"filters": filters, "prices": MarketPrices.current().cache_key},
		domains,
		compute,
		ttl=ttl,
		should_cache=bool,
	)
