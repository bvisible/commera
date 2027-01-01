# //// Neoffice — added file (no upstream equivalent)
"""What a product page and a product card say beyond Commera's own: price on request and backorder.

Every function answers an empty result when nothing is flagged, so the payloads stay what they were.
"""

import frappe
from frappe.utils import flt

from commera import guest_gates, shop  # //// Neoffice — see mark_sign_in_to_order
from commera.shop_contact import get_contact
from commera.webshop_catalog import shop_sheet


def get_on_request_item_codes(item_codes) -> set[str]:
	"""The items the merchant flagged "price on request", all at once."""
	return shop_sheet.get_ticked(item_codes, shop_sheet.PRICE_ON_REQUEST) if item_codes else set()


def mark_on_request(lines: list[dict]) -> None:
	"""A line on request says it, and not « not available ». In a cart that is a request it is asked for with
	the others (`on_request`); one that is paid waits until it is taken out (`price_on_request`)."""
	waiting = {line["item_code"] for line in lines if not line["available"]}
	if not waiting:
		return
	asked = get_on_request_item_codes(waiting)
	mark = "on_request" if guest_gates.has_request_cart() else "price_on_request"
	for line in lines:
		if line["item_code"] in asked:
			line[mark] = True


def find_unpriced_sizes(item_codes: list) -> set[str]:
	"""The sizes nobody can buy for want of a price; one "on request" needs none, nor does the gift card, sold at the amounts
	of its settings. Asked by the publish button and the « To complete » tab (upstream wrote the rule in catalog/publish.py)."""
	from commera.catalog.pricing import get_buyable_rates  # it reads this module through the base prices
	from commera.commera_loyalty.sales import get_card_item

	rates = get_buyable_rates(item_codes)
	needs_none = get_on_request_item_codes(item_codes) | {get_card_item()}
	return {code for code in item_codes if rates.get(code, 0) <= 0 and code not in needs_none}


def is_on_request(item_code: str) -> bool:
	from commera.catalog.base_prices import has_items_on_request  # it imports this module

	return has_items_on_request() and bool(get_on_request_item_codes([item_code]))


def show_first_price(item_price, method=None) -> None:
	"""Item Price after_insert: an item on request for want of a price shows the first one the shop has for it. One set
	on request although it has a price stays so (base_prices.has_items_on_request)."""
	if not get_on_request_item_codes([item_price.item_code]):
		return
	if list(get_shop_prices([item_price.item_code])) == [item_price.name]:
		shop_sheet.write_item(item_price.item_code, {shop_sheet.PRICE_ON_REQUEST: 0})


def get_shop_prices(item_codes: list) -> dict[str, str]:
	"""{Item Price: item} of the prices the shop's own lists hold for these items; a reseller's list is not one."""
	from commera.localization.market_prices import (
		MarketPrices,
	)  # it reads this module through the base prices

	lists = MarketPrices.of(None).price_lists
	if not lists:
		return {}
	filters = {
		"item_code": ["in", item_codes],
		"price_list": ["in", lists],
		"selling": 1,
		"customer": ["is", "not set"],
		"price_list_rate": [">", 0],
	}
	return dict(frappe.get_all("Item Price", filters=filters, fields=["name", "item_code"], as_list=True))


def has_item_field(fieldname: str) -> bool:
	return bool(frappe.get_meta("Item").has_field(fieldname))


def mark_sign_in_to_order(flags: dict) -> None:
	"""//// Neoffice — a shop for businesses: the visitor sees the product and signs in to order (shop.py), unless
	nobody orders there."""
	if shop.refuses_visitor_orders() and guest_gates.get_buying_mode() != shop.CATALOGUE:
		flags["sign_in_to_order"] = True


def get_variant_flags(item_code: str, price: float | None, stock: dict, wholesale: bool = False) -> dict:
	"""Flags for one size: on request when flagged (no price is read then), on backorder when it sells beyond an empty
	shelf."""
	flags = {}
	if guest_gates.hides_prices():
		flags["prices_hidden"] = True
	if guest_gates.shows_no_price():  # //// Neoffice — signing in would not help: a buyer asks
		flags["price_on_request"] = True
	elif not flags and price is None and (wholesale or is_on_request(item_code)):  # wholesale: no price
		flags["price_on_request"] = True
	if stock.get("backorder") and flt(stock.get("stock_qty")) <= 0:
		flags["backorder"] = True
	mark_sign_in_to_order(flags)  # //// Neoffice
	return flags


def get_product_flags(variants: list[dict]) -> dict:
	"""Flags for a product page: on request when no size is priced and one is flagged, else per size."""
	flags = {}
	if guest_gates.hides_prices():
		flags["prices_hidden"] = True
	# //// Neoffice — a shop that takes quote requests: no cart on the page, the shop's contact details instead.
	if guest_gates.is_quote_mode():
		flags["quote_mode"] = True
		flags["contact"] = get_contact()
	# //// Neoffice — a shop that shows its products and sells none of them.
	if guest_gates.get_buying_mode() == shop.CATALOGUE:
		flags["catalogue_only"] = True
	asked = any(variant.get("price_on_request") for variant in variants) and all(
		variant["price"] is None for variant in variants
	)
	# //// Neoffice — prices shown to nobody: also a page without a size on sale never says to sign in.
	if asked or guest_gates.shows_no_price():
		flags["price_on_request"] = True
	# //// Neoffice — one size among priced ones is asked for too, but where nothing is sold: there the price shown is all.
	one_is_asked = any(variant.get("price_on_request") for variant in variants)
	if flags.get("price_on_request") or (one_is_asked and not flags.get("catalogue_only")):
		flags["contact"] = get_contact()
	if any(variant.get("backorder") for variant in variants):
		flags["backorder"] = True
	mark_sign_in_to_order(flags)  # //// Neoffice
	return flags


def get_card_flags(
	card: dict, price: float | None, wholesale: bool = False, on_request: set[str] | None = None
) -> dict:
	"""Flags for a product card, from the sizes it holds. `on_request`: its items on request, when a list has read them."""
	flags = {}
	if guest_gates.hides_prices():
		flags["prices_hidden"] = True
	if guest_gates.is_quote_mode():
		flags["quote_mode"] = True  # //// Neoffice — a shop that takes quote requests
	if guest_gates.shows_no_price():  # //// Neoffice — signing in would not help: a buyer asks
		flags["price_on_request"] = True
	elif not flags.get("prices_hidden") and price is None:
		# //// Neoffice — a wholesale buyer's unpriced item is on request, as the old shop showed it.
		item_codes = [size["item_code"] for size in card["sizes"]]
		if on_request is None and not wholesale:
			on_request = get_on_request_item_codes(item_codes)
		if wholesale or on_request.intersection(item_codes):
			flags["price_on_request"] = True
	mark_sign_in_to_order(flags)  # //// Neoffice
	return flags
