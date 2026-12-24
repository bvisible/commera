"""The prices of the request's market, from its own price lists. Commera converts no currency, so a
secondary market sells only items with a price in its sale or compare-at price list."""

from dataclasses import dataclass

import frappe
from frappe.utils.data import flt

from commera import shop  # //// Neoffice — several shops (shop.py)
from commera.b2b.neo_settings import (  # //// Neoffice
	get_buyer_customer,
	get_default_wholesale_list,
	get_own_list,
	is_reseller,
	sells_in,
)
from commera.base_prices import get_public_rates
from commera.commera_b2b.customer_list import get_customer_list  # //// Neoffice
from commera.localization.markets import PRIMARY_MARKET, Market
from commera.localization.resolver import get_localization
from commera.utils import get_store_currency


@dataclass(frozen=True)
class MarketPrices:
	# The handle of the market priced in. Lists and currency alone may match another market's.
	handle: str
	# The store's lists and currency: the primary market, or a market with no lists of its own.
	uses_store_prices: bool
	sale_price_list: str | None
	compare_at_price_list: str | None
	currency: str
	wholesale: bool = False
	# //// Neoffice — prices of this buyer alone: no shared cache and no search index holds them.
	personal: bool = False

	@classmethod
	def current(cls) -> "MarketPrices":
		# //// Neoffice — the buyer's own list, else the shop's, else a reseller's default wholesale list.
		base = cls.of(get_localization().market)
		return base.for_buyer(get_buyer_customer(), shop.get_price_list())

	def for_buyer(self, customer, shop_list: str | None, stamp: str | None = None) -> "MarketPrices":
		"""//// Neoffice — one order of price lists for the page, the cart and its document."""
		own = get_own_list(self.currency, customer)
		if not is_reseller(customer, stamp):
			if not own:
				return self.for_shop(shop_list)
			if own == self.sale_price_list:
				return self
			return MarketPrices(self.handle, False, own, None, self.currency, personal=True)
		name = own or (shop_list if sells_in(shop_list, self.currency) else None)
		# //// Neoffice — a list of their own in another currency leaves them at the public price, as upstream does.
		if not name and not get_customer_list(customer):
			name = get_default_wholesale_list(self.currency)
		if not name:
			return self
		# Public compare-at prices would silently make missing wholesale items purchasable at retail.
		return MarketPrices(self.handle, False, name, None, self.currency, wholesale=True, personal=True)

	@classmethod
	def of(cls, market: Market | None) -> "MarketPrices":
		"""Store lists are read here: a cached localization may predate them. A market without a sale
		list (before the schema sync, or one the backfill could not fill) keeps the store prices."""
		if market and not market.is_primary and market.sale_price_list:
			return cls(
				market.handle, False, market.sale_price_list, market.compare_at_price_list, market.currency
			)
		settings = frappe.get_cached_doc("Commera Settings")
		handle = market.handle if market else PRIMARY_MARKET
		return cls(handle, True, settings.sale_price_list, settings.default_price_list, get_store_currency())

	def for_shop(self, price_list: str | None) -> "MarketPrices":
		"""//// Neoffice — the shop's own list as the public price, if it sells in this currency."""
		if not price_list or price_list == self.sale_price_list:
			return self
		fields = ["enabled", "selling", "currency"]
		listed = frappe.db.get_value("Price List", price_list, fields, as_dict=True)
		if not listed or not listed.enabled or not listed.selling or listed.currency != self.currency:
			return self
		return MarketPrices(self.handle, False, price_list, None, self.currency)

	@property
	def cache_key(self) -> str:
		"""Part of the key of any cache that holds prices or filters by them."""
		return f"{self.sale_price_list}|{self.compare_at_price_list}"

	def price(self, sale: float | None, compare_at: float | None) -> float | None:
		"""The sale rate, else the compare-at rate as the full price. None when neither list prices the
		item: it is not for sale, in any market."""
		if sale is not None:
			return flt(sale)
		if compare_at is not None:
			return flt(compare_at)
		return None

	def compare_at(self, price: float | None, compare_at: float | None) -> float | None:
		"""The struck-through price: only above the price paid."""
		if price is None or not compare_at or flt(compare_at) <= price:
			return None
		return flt(compare_at)

	@property
	def price_lists(self) -> list[str]:
		return [name for name in (self.sale_price_list, self.compare_at_price_list) if name]

	def get_unavailable(self, item_codes: list[str]) -> set[str]:
		"""Items neither list prices. A cart cannot sell them in any market, the primary one included."""
		sale, compare_at = self.get_base_rates(item_codes)
		return set(item_codes) - set(sale) - set(compare_at)

	def get_base_rates(self, item_codes: list[str]) -> tuple[dict[str, float], dict[str, float]]:
		"""(sale, compare-at) rates by item code: base_prices.get_public_rates, per sales UOM."""
		sale, compare_at = {}, {}
		# //// Neoffice — shown_only: an item on request has no price in the shop, whatever its lists hold (base_prices.py).
		# //// A buyer's own list was agreed with them: its prices stay.
		for row in get_public_rates(item_codes, self.price_lists, shown_only=not self.personal):
			if row.price_list == self.sale_price_list:
				sale[row.item_code] = flt(row.rate)
			if row.price_list == self.compare_at_price_list:
				compare_at[row.item_code] = flt(row.rate)
		return sale, compare_at
