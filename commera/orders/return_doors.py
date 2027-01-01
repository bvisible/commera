# //// Neoffice — added file (no upstream equivalent)
"""What the after-sales page of the account (neoffice_theme `my-requests`, its hook `neo_shop_returns`) says of the shop: what
the signed-in buyer may still send back, and each return or exchange they asked for."""

import frappe
from frappe import _
from frappe.query_builder import Order
from frappe.utils import add_days, cint, cstr, flt, getdate

from commera.orders.access import get_shopper_order_condition
from commera.orders.exchanges import get_order_page
from commera.orders.neo_lifecycle import say_size
from commera.orders.return_requests import read_requests, takes_requests
from commera.orders.return_window import get_return_period
from commera.orders.returns import read_return_windows
from commera.sdk import STORE_ORDER_TYPE

MAX_ORDERS = 200
MAX_OPEN = 20  # orders whose lines are read one by one
DAYS_ON_THE_WAY = 60  # a parcel may leave and arrive long after the order
TONES = {
	"requested": "amber",
	"accepted": "blue",
	"received": "blue",
	"refunded": "green",
	"settled": "green",
	"exchanged": "green",
}


def is_offered() -> bool:
	"""Hook `neo_shop_takes_returns`: whether the account's menu names that page for the shop alone."""
	return frappe.session.user != "Guest" and takes_requests()


def get_returns() -> dict | None:
	user = frappe.session.user
	if user == "Guest":
		return None
	orders, offered = read_own_orders(user), takes_requests()
	requests = read_requests(list(orders))
	if not requests and not offered:
		return None
	windows = read_open_windows(orders) if offered else {}
	goods = read_goods([*windows, *(cstr(request.sales_order) for request in requests)])
	return {
		"returnable": describe_returnable(windows, goods),
		"requests": [
			describe_request(request, goods.get(cstr(request.sales_order), {})) for request in requests
		],
	}


def read_own_orders(user: str) -> dict[str, frappe._dict]:
	"""The orders this buyer may send something back from: those they placed, not all their company's."""
	order = frappe.qb.DocType("Sales Order")
	rows = (
		frappe.qb.from_(order)
		.select(order.name, order.creation, order.per_delivered)
		.where(get_shopper_order_condition(user))
		.where((order.docstatus == 1) & (order.order_type == STORE_ORDER_TYPE))
		.orderby(order.creation, order=Order.desc)
		.limit(MAX_ORDERS)
	).run(as_dict=True)
	return {cstr(row.name): row for row in rows}


def read_open_windows(orders: dict) -> dict[str, list[dict]]:
	"""{order: the windows still open}, for the orders recent enough to have one."""
	oldest = getdate(add_days(getdate(), -get_return_period() - DAYS_ON_THE_WAY))
	recent = [
		name
		for name, order in orders.items()
		if flt(order.per_delivered) and getdate(order.creation) >= oldest
	]
	found = {}
	for name in recent[:MAX_OPEN]:
		if windows := [window for window in read_return_windows(name) if window["is_open"]]:
			found[name] = windows
	return found


def read_goods(order_names: list[str]) -> dict[str, dict]:
	"""{order: {item: its line as the order's page shows it}}."""
	from commera.sdk.orders import read_order_results

	names = list(dict.fromkeys(order_names))
	results = read_order_results(names, (), include_tags=False) if names else {}
	return {
		name: {cstr(item["item_code"]): item for item in order["items"]} for name, order in results.items()
	}


def describe_returnable(windows: dict, goods: dict) -> dict | None:
	if not windows:
		return None
	orders = []
	for name, opened in windows.items():
		codes = dict.fromkeys(cstr(code) for window in opened for code in window["items"])
		items = [describe_item(name, code, goods.get(name, {})) for code in codes]
		until = getdate(opened[0]["return_by"])
		orders.append({"name": name, "url": get_drawer(name), "until": until, "items": items})
	orders.sort(key=lambda order: order["until"])
	return {
		"count": sum(count_units(opened) for opened in windows.values()),
		"until": orders[0]["until"],
		"url": orders[0]["url"] if len(orders) == 1 else None,
		"orders": orders,
	}


def count_units(windows: list[dict]) -> int:
	"""Pieces; what is sold by weight or by length counts for one."""
	quantities = [flt(qty) for window in windows for qty in window["items"].values()]
	return sum(cint(qty) if qty == cint(qty) else 1 for qty in quantities)


def describe_item(order_name: str, item_code: str, lines: dict) -> dict:
	line = lines.get(item_code) or {}
	choice = (cstr(line.get("option")), cstr(say_size(line.get("size"))))
	return {
		"title": line.get("title") or item_code,
		"meta": " \u00b7 ".join(filter(None, choice)),
		"image": get_public(line.get("image")),
		"url": get_drawer(order_name, item_code),
	}


def get_public(image: str | None) -> str | None:
	return None if cstr(image).startswith("/private/") else image or None


def get_drawer(order_name: str, item_code: str | None = None) -> str:
	"""The order's page, with the drawer to return or exchange an item open."""
	asked = {"return": 1, **({"item": item_code} if item_code else {})}
	return get_order_page(order_name, **asked)


def describe_request(request, lines: dict) -> dict:
	from commera.shop_themes import returns_view

	titles = {code: line.get("title") for code, line in lines.items()}
	card = returns_view.describe_request(request, titles, request.currency)
	first = lines.get(cstr(request.lines[0].item_code)) or {}
	reasons = dict.fromkeys(_(line.reason) for line in request.lines if line.reason)
	return {
		"title": card["title"],
		"meta": " \u00b7 ".join([cstr(request.sales_order), *reasons]),
		"meta_short": cstr(request.sales_order),
		"image": get_public(first.get("image")),
		"at": request.creation,
		"state": {"label": card["state"]["label"], "tone": TONES.get(card["state"]["key"], "neutral")},
		"url": get_order_page(request.sales_order),
	}
