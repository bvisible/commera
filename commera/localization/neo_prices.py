# //// Neoffice — added file (no upstream equivalent)
"""What we add to MarketPrices: whose list the reader pays from, and the prices they read once the ERP's rules are applied."""

from dataclasses import replace

import frappe

from commera.b2b.neo_settings import get_default_wholesale_list, get_own_list, is_reseller, sells_in
from commera.commera_b2b.customer_list import get_customer_list
from commera.webshop_catalog import shown_prices


class ReaderPrices:
	def for_buyer(self, customer, shop_list: str | None, stamp: str | None = None):
		"""One order of price lists for the page, the cart and its document: the buyer's own list, else the shop's, else a
		reseller's default wholesale list."""
		read = replace(self, customer=customer.get("name") if customer else None)
		own = get_own_list(self.currency, customer)
		if not is_reseller(customer, stamp):
			if not own:
				return read.for_shop(shop_list)
			if own == self.sale_price_list:
				return read
			return read.with_list(own, personal=True)
		name = own or (shop_list if sells_in(shop_list, self.currency) else None)
		# A list of their own in another currency leaves them at the public price, as upstream does.
		if not name and not get_customer_list(customer):
			name = get_default_wholesale_list(self.currency)
		if not name:
			return read
		# Public compare-at prices would silently make missing wholesale items purchasable at retail.
		return read.with_list(name, wholesale=True, personal=True)

	def for_shop(self, price_list: str | None):
		"""The shop's own list as the public price, if it sells in this currency."""
		if not price_list or price_list == self.sale_price_list:
			return self
		fields = ["enabled", "selling", "currency"]
		listed = frappe.db.get_value("Price List", price_list, fields, as_dict=True)
		if not listed or not listed.enabled or not listed.selling or listed.currency != self.currency:
			return self
		return self.with_list(price_list)

	def with_list(self, price_list: str, **values):
		"""The same market and reader, priced from this list alone."""
		lists = {"sale_price_list": price_list, "compare_at_price_list": None}
		return replace(self, uses_store_prices=False, **lists, **values)

	@property
	def for_one_buyer(self) -> bool:
		"""Prices no shared cache may hold: the buyer's own list, or a rule of the ERP that names them."""
		return self.personal or bool(shown_prices.get_named_buyer(self))

	def get_shown_rates(self, item_codes: list[str]) -> tuple[dict[str, float], dict[str, float]]:
		"""get_base_rates less what a Pricing Rule of the ERP takes off one piece: what a shopper reads, as the cart charges
		it. Never what a document is given: ERPNext would take the rule off twice."""
		return shown_prices.take_off(self, *self.get_base_rates(item_codes))
