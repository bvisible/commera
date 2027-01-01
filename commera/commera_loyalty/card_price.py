# //// Neoffice — added file (no upstream equivalent). What the shop sells its gift card at.
"""The amounts of the card are its settings', never the price list's: the tills read that list too, and ask the cashier for
the amount of a card listed at 0.00. The shop shows the smallest one, whatever the list holds, and writes nothing there."""

import functools

import erpnext
import frappe
from frappe import _
from frappe.query_builder import Case
from frappe.utils.data import flt

from commera.checkout import item_price_guard

SETTINGS = "Commera Gift Card Settings"


def get_card_rate(price_lists, personal: bool = False) -> tuple[str, float] | None:
	"""(the card's item, its smallest amount) in a shop that sells at these lists; None where it sells no card: in another money
	than the company's, which a card holds, or on request, as the merchant chose. A buyer's own list (`personal`) keeps it."""
	from commera.commera_loyalty.sales import get_card_item
	from commera.webshop_catalog.storefront import is_on_request

	price_list = next((name for name in price_lists if name), None)
	item = get_card_item() if price_list else None
	if not item or not (offered := get_range()) or not is_in_company_money(price_list):
		return None
	return None if not personal and is_on_request(item) else (item, offered[0])


def is_in_company_money(price_list: str) -> bool:
	"""The store's own lists always are (markets.PRICE_FIELDS); another market's or a buyer's says its currency."""
	from commera.commera_loyalty.points import get_cart_company

	store = frappe.get_cached_doc("Commera Settings")
	if price_list in (store.get_sale_price_list(), store.get_default_price_list()):
		return True
	currency = frappe.get_cached_value("Price List", price_list, "currency")
	return currency == erpnext.get_company_currency(get_cart_company())


def get_range() -> tuple[float, float] | None:
	"""The smallest and the largest amount: the ones the shop offers, or what a shopper may write where it offers none."""
	settings = frappe.get_cached_doc(SETTINGS)
	offered = settings.get_amounts() or settings.get_limits()
	return (flt(min(offered)), flt(max(offered))) if min(offered) > 0 else None


def get_shown_range(item_codes) -> dict | None:
	"""What the merchant's list of products says the card costs, None for another product."""
	from commera.commera_loyalty.sales import get_card_item

	if get_card_item() not in item_codes or not (offered := get_range()):
		return None
	return {"price_from": offered[0], "price_to": offered[1], "compare_at": None}


def set_rates(item_codes, prices, sale: dict, compare_at: dict):
	"""The card's amount in the rates read for `item_codes` by `prices` (market_prices.py), in place of the list's."""
	card = get_card_rate(prices.price_lists, prices.personal)
	if card and card[0] in item_codes:
		sale[card[0]] = card[1]
		compare_at.pop(card[0], None)


def set_list_rates(rates: dict, price_lists):
	"""As set_rates, in the rates of each list the search index reads (price_markets.py)."""
	for price_list in price_lists:
		if card := get_card_rate([price_list]):
			listed = rates.setdefault(price_list, {"rate": {}, "upto": {}})
			listed["rate"][card[0]] = card[1]
			listed["upto"].pop(card[0], None)


def set_sql_rates(card: tuple | None, size, sale, compare_at) -> tuple:
	"""As set_rates, for the rates of the sizes in SQL (card_prices.py)."""
	if not card:
		return sale, compare_at
	return (
		Case().when(size.item_code == card[0], card[1]).else_(sale),
		Case().when(size.item_code != card[0], compare_at),
	)


def show_new_amounts(items):
	"""After a save of the settings: the pages kept drawn and the search index show what the card costs now."""
	from commera.localization.market_prices import MarketPrices
	from commera.search.price_sync import queue_price_reindex
	from commera.storefront.cache import bump_prices_and_shop

	price_lists = MarketPrices.of(None).price_lists
	if cards := {item for item in items if item}:
		queue_price_reindex([(item, name) for item in sorted(cards) for name in price_lists])
	bump_prices_and_shop()


def withdraw(item_code: str):
	"""An item that is the card no more is sold at its lists again. At 0.00 in one of them, by its own price or its template's, it
	would be given away, unless its price is on request: its page leaves the shop, and so do the carts that hold it."""
	from commera.catalog.base_prices import public_rates_query
	from commera.catalog.publish import publish_variants
	from commera.search.price_sync import get_published_variants
	from commera.webshop_catalog import website_items

	price_lists = frappe.get_all("Price List", {"selling": 1, "enabled": 1}, pluck="name")
	rates = (
		public_rates_query(price_lists, [item_code], shown_only=True).run(as_dict=True) if price_lists else []
	)
	pages = get_published_variants([item_code]) if any(flt(row.rate) <= 0 for row in rates) else []
	if not pages:
		return
	publish_variants(0, names=pages)
	website_items.sync_published(pages)
	frappe.msgprint(
		_(
			"{0} is no longer your gift card, and your price list has it at zero: its page is now offline."
		).format(frappe.get_cached_value("Item", item_code, "item_name") or item_code),
		title=_("Gift card"),
		indicator="orange",
	)


def withdraw_former_cards(item_codes):
	from commera.commera_loyalty.sales import get_card_item

	for item_code in sorted({*item_codes} - {get_card_item(), None, ""}):
		withdraw(item_code)


def guard_price_lists():
	"""before_request and before_job. ERPNext writes what a line is sold at in a list without a price, or over it (its Stock
	Settings): the first card sold at a till would be the price of every card after it. A cart's lines are skipped already."""
	is_cart_line = item_price_guard.is_cart_line
	if getattr(is_cart_line, "knows_the_card", False):
		return

	@functools.wraps(is_cart_line)
	def is_cart_line_or_card(ctx) -> bool:
		from commera.commera_loyalty.sales import get_card_item

		card = get_card_item()
		return bool(card and ctx.item_code == card) or is_cart_line(ctx)

	is_cart_line_or_card.knows_the_card = True
	item_price_guard.is_cart_line = is_cart_line_or_card


def list_at_zero(item_code: str):
	"""A card the shop has just made is at 0.00 in its lists, as those of the tills are: the till asks the cashier its amount."""
	from commera.localization.market_prices import MarketPrices

	for price_list in dict.fromkeys(MarketPrices.of(None).price_lists):
		price = {"doctype": "Item Price", "item_code": item_code, "price_list": price_list, "selling": 1}
		frappe.get_doc({**price, "price_list_rate": 0}).insert()
