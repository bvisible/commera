import frappe
from frappe import _
from frappe.utils.data import cstr, flt

from commera.catalog.stock import get_available_stocks, lock_order_shortfalls
from commera.catalog.variants import get_listed_items
from commera.checkout.prices import describe_items
from commera.localization.market_prices import MarketPrices
from commera.sdk.lines import LineProducts
from commera.webshop_catalog import sources  # //// Neoffice — the store and the supplier stock

# //// Neoffice — the old shop took 500 lines: a trade order of a few hundred items is a cart, not an abuse.
MAX_CART_LINES = 500


def get_cart_item_codes(items) -> list[str]:
	"""Distinct item codes of browser cart lines. Refuses more than a cart can hold."""
	if len(items) > MAX_CART_LINES:
		frappe.throw(_("A cart holds at most {0} lines.").format(MAX_CART_LINES))
	return list(
		dict.fromkeys(
			cstr(entry.get("variant", {}).get("item_code"))
			for entry in items
			if entry.get("variant", {}).get("item_code")
		)
	)


def get_cart_price(item_code: str, prices: MarketPrices | None = None) -> tuple[float | None, float | None]:
	return get_cart_prices([item_code], prices)[item_code]


def get_cart_prices(
	item_codes: list[str], prices: MarketPrices | None = None
) -> dict[str, tuple[float | None, float | None]]:
	"""(compare-at, price) by item code, read in one query."""
	prices = prices or MarketPrices.current()
	sale, compare_at = prices.get_shown_rates(item_codes)  # //// Neoffice — see shown_prices.py
	result = {}
	for item_code in item_codes:
		price = prices.price(sale.get(item_code), compare_at.get(item_code))
		result[item_code] = (flt(compare_at.get(item_code)) if price is not None else None, price)
	return result


def validate_items_listed(item_codes):
	"""Refuse items no published product sells, such as an internal ERPNext item."""
	item_codes = {cstr(item_code) for item_code in item_codes if item_code}
	if unlisted := item_codes - get_listed_items(list(item_codes), sellable_only=True):
		frappe.throw(_("{0} is not for sale.").format(describe_items(unlisted)))


def get_stock_shortfalls(items, *, from_quotation=False) -> list[str]:
	"""Cart lines the warehouse cannot fulfil, as shopper-facing strings. Empty when the cart is sellable."""
	warehouse = frappe.get_cached_value("Commera Settings", "Commera Settings", "ecommerce_warehouse")
	# The browser limit applies before a promotion adds free lines to a server-built quotation.
	codes = (
		list(dict.fromkeys(row["variant"]["item_code"] for row in items))
		if from_quotation
		else get_cart_item_codes(items)
	)
	stock_by_item_code = get_available_stocks(codes, warehouse)

	shortfalls = []
	quantities = {}
	for entry in items:
		code = cstr(entry.get("variant", {}).get("item_code"))
		# //// Neoffice — upstream sums the lines of an item; ours are sold from the store or from a supplier, and
		# each stock must hold its own lines: a sum over the item lets one source sell what only the other has.
		line = (code, entry.get("warehouse") or None)
		quantities[line] = quantities.get(line, 0) + flt(entry.get("qty", 1))
	for (item_code, source), requested_qty in quantities.items():  # //// Neoffice — see above
		stock_detail = stock_by_item_code.get(item_code, {})
		if not item_code or stock_detail.get("unlimited"):
			continue

		available_qty = sources.get_line_quantity(item_code, source, stock_detail)  # //// Neoffice
		if requested_qty > available_qty:
			shortfalls.append(
				{
					"item_code": item_code,
					"needed": requested_qty,
					"available": max(available_qty, 0),
					"source": source,  # //// Neoffice — the stock that falls short is named
				}
			)

	return describe_shortfalls(shortfalls)


def describe_shortfalls(shortfalls: list[dict]) -> list[str]:
	products = LineProducts([row["item_code"] for row in shortfalls])
	return [
		_("{0} - Requested: {1}, In Stock: {2}").format(
			# //// Neoffice — with the stock that falls short, when the line names one
			sources.name_with_source(products.get_label(row["item_code"]), row.get("source")),
			f"{row['needed']:g}",
			f"{row['available']:g}",
		)
		for row in shortfalls
	]


def validate_stock_available(items, *, from_quotation=False):
	"""Refuse a cart the warehouse cannot fulfil.
	The cart page's check lives in the browser - a tampered client otherwise posts any quantity it likes."""
	refuse_shortfalls(get_stock_shortfalls(items, from_quotation=from_quotation))


def hold_order_stock(sales_order):
	refuse_shortfalls(describe_shortfalls(lock_order_shortfalls(sales_order)))


def refuse_shortfalls(shortfalls: list[str]):
	if not shortfalls:
		return

	frappe.throw(
		_("Some items are out of stock:") + "<br> " + "<br> ".join(shortfalls),
		title=_("Out Of Stock"),
	)
