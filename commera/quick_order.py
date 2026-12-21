# //// Neoffice — added file (no upstream equivalent): the old shop's quick order fills the shop's cart.
"""webshop's quick order writes a Quotation that Commera's cart never reads. Here webshop's rules still judge each
line, and the accepted ones go to Commera's cart; without the shop's account, webshop's method runs as before."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, strip_html

from commera import account_menu
from commera.api.storefront import rate_limited_guest_api
from commera.base_prices import get_sales_units
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import (
	get_max_line_quantity,
	get_session_cart,
)
from commera.localization import url
from commera.localization.market_prices import MarketPrices
from commera.plugin_events import get_listed_items
from commera.sdk import cart as cart_sdk
from commera.sdk.format import money


@rate_limited_guest_api("POST", limit=600, seconds=60 * 60)
def add_lines(lines):
	"""Takes the place of `webshop.webshop.quick_order.api.add_lines` (hooks.py), with the same answer."""
	from webshop.webshop.quick_order import api as old_quick_order

	if not account_menu.shop_account_is_on():
		return old_quick_order.add_lines(lines)

	party = old_quick_order.require_shopper()
	old_quick_order.require_login_to_buy()
	# The shop's cart keeps one line per item: the same item asked from two stock sources is one wish.
	wanted = {}
	for (item_code, _warehouse), qty in old_quick_order._parse_lines(lines).items():
		wanted[item_code, None] = wanted.get((item_code, None), 0) + qty
	settings = old_quick_order.cart_settings()
	held = get_held_quantities()
	prices = MarketPrices.current()  # //// Neoffice — the list the cart charges this buyer
	accepted, capped, refused = old_quick_order._check_lines(
		wanted,
		[frappe._dict(item_code=item_code, qty=qty, warehouse=None) for item_code, qty in held.items()],
		settings,
		False,  # the shop's cart holds no stock source per line
		party,
		# //// Neoffice — the old shop puts its own list before the buyer's: read it only for the store's prices.
		old_quick_order.customer_price_list(settings, party)
		if prices.uses_store_prices
		else prices.sale_price_list,
	)

	listed = get_listed_items([item_code for item_code, _warehouse, _qty in accepted], sellable_only=True)
	most = get_max_line_quantity()
	new_lines = []
	for item_code, _warehouse, qty in accepted:
		if item_code not in listed:
			reason = _("This item is not available in this shop.")
			refused.append({"item_code": item_code, "qty": qty, "reason": reason})
			continue
		room = most - held.get(item_code, 0)
		if room <= 0:
			reason = _("You can add at most {0} of an item.").format(most)
			refused.append({"item_code": item_code, "qty": qty, "reason": reason})
			continue
		if qty > room:
			capped.append({"item_code": item_code, "asked": qty, "kept": room, "available": most})
			qty = room
		new_lines.append({"item_code": item_code, "qty": cint(qty), "attributes": None})

	added = []
	for line in new_lines:
		if reason := add_one_line(line):
			refused.append({"item_code": line["item_code"], "qty": line["qty"], "reason": reason})
		else:
			added.append({"item_code": line["item_code"], "qty": line["qty"]})

	priced = cart_sdk.get_priced_cart()
	total = flt(priced["total"]) if priced else 0
	return {
		"added": added,
		"capped": capped,
		"refused": refused,
		"cart": {
			"qty": sum(line["qty"] for line in priced["lines"]) if priced else 0,
			"total": total,
			"formatted_total": money(total, priced["currency"] if priced else None),
			"url": url("/cart"),
		},
	}


@rate_limited_guest_api("POST", limit=600, seconds=60 * 60)
def get_matrix(template):
	"""Takes the place of `webshop.webshop.quick_order.api.get_matrix` (hooks.py), with the same answer."""
	from webshop.webshop.quick_order import api as old_quick_order

	matrix = old_quick_order.get_matrix(template)
	if account_menu.shop_account_is_on():
		prices = MarketPrices.current()
		if not prices.uses_store_prices:  # //// Neoffice — a buyer's own list, or the shop's
			price_for_wholesale(matrix, prices)
	return matrix


def price_for_wholesale(matrix: dict, prices: MarketPrices):
	"""The old grid prices from the cart's default list; the shop's cart charges the buyer's own."""
	item_codes = [row["item_code"] for row in matrix["variants"]]
	sale, _compare_at = prices.get_base_rates(item_codes)
	units = get_sales_units(item_codes)
	for row in matrix["variants"]:
		price = sale.get(row["item_code"])
		row["price"] = price
		row["formatted_price"] = None if price is None else money(price, prices.currency)
		row["list_price"] = row["formatted_list_price"] = None
		row["uom"] = units.get(row["item_code"]) or row["uom"]
	matrix["currency"] = prices.currency


def add_one_line(line: dict) -> str | None:
	"""Put one line in the shop's cart; the cart's reason when it refuses it. One at a time, so that a line it
	refuses (no price in this market, the cart full, the stock of the shop's warehouse) leaves the others in."""
	frappe.db.savepoint("quick_order_line")
	try:
		cart_sdk.add_lines([line])
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point="quick_order_line")
		frappe.clear_last_message()
		return strip_html(cstr(error))
	return None


def get_held_quantities() -> dict:
	"""What the shop's cart already holds, per item: webshop's stock rule counts it."""
	cart = get_session_cart(for_update=False)
	held = {}
	for line in cart.lines if cart else []:
		held[line.item_code] = held.get(line.item_code, 0) + cint(line.qty)
	return held
