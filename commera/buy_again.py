# //// Neoffice — added file (no upstream equivalent): « Buy again » on an order of the account.
"""What of a past order the shop still sells today, as lines for the cart. The cart's own checks decide."""

from frappe.utils import cint, cstr, flt

from commera.catalog.stock import get_available_stocks, get_quantity_available
from commera.catalog.variants import get_listed_items
from commera.localization.market_prices import MarketPrices
from commera.webshop_catalog.sources import get_item_sources, get_shop_warehouse
from commera.webshop_catalog.website_items import get_variants_off_sale


def get_lines_to_buy_again(order: dict) -> dict:
	"""{"lines": [{item_code, qty}], "left_out": [titles]}: a gift and a gift card are never bought by this button."""
	wanted, titles = {}, {}
	for item in order["items"]:
		if item.get("gift_card") or flt(item["rate"]) <= 0:
			continue
		code = cstr(item["item_code"])
		wanted[code] = wanted.get(code, 0) + max(cint(item["qty"]), 1)
		titles[code] = item["title"]
	codes = list(wanted)
	if not codes:
		return {"lines": [], "left_out": []}
	sold = {cstr(code) for code in get_listed_items(codes, sellable_only=True)}
	sold -= {cstr(code) for code in MarketPrices.current().get_unavailable(codes)}
	sold -= get_variants_off_sale(codes)
	stocks = get_available_stocks(list(sold), get_shop_warehouse()) if sold else {}
	lines = []
	for code in codes:
		if code not in sold:
			continue
		# An item also sold from a supplier's stock is not over when the shop's shelf is empty.
		left = None if get_item_sources(code) else get_quantity_available(stocks[code])
		qty = wanted[code] if left is None else min(wanted[code], cint(left))
		if qty > 0:
			lines.append({"item_code": code, "qty": qty})
	bought = {line["item_code"] for line in lines}
	return {"lines": lines, "left_out": [titles[code] for code in codes if code not in bought]}
