# //// Neoffice — added file (no upstream equivalent)
"""What an order line held by a supplier's stock can ship today: only what has arrived for it."""

import frappe
from erpnext.stock.stock_ledger import NegativeStockError, is_negative_stock_allowed
from frappe import _
from frappe.utils import cstr, flt

from commera.commera_loyalty.sales import get_card_items
from commera.webshop_catalog import sources

OPEN_RESERVATION = ["not in", ["Delivered", "Cancelled"]]


def read_line_supply(sales_order: str) -> dict[str, frappe._dict]:
	"""By order line name, for the lines a listed source holds: its name, the date it is awaited for, its purchase orders and, for
	a supplier's, what arrived (`ready`), where ({warehouse: units}, `places`), and where a package leaves from (`warehouse`)."""
	engine = sources.get_engine()
	if not engine:
		return {}
	from commera.refunds import is_cancelled
	from commera.webshop_catalog.order_warehouses import get_sold_from

	order = frappe.db.get_value(
		"Sales Order", sales_order, ["docstatus", "custom_ecommerce_status"], as_dict=True
	)
	is_expected = bool(order) and not is_cancelled(order)
	supply, cards = {}, get_card_items()
	fields = ["name", "item_code", "quotation_item", "warehouse", "delivery_date"]
	lines = frappe.get_all(
		"Sales Order Item",
		filters={"parent": sales_order, "parenttype": "Sales Order"},
		fields=[*fields, "delivered_qty", "returned_qty", "qty"],
	)
	sold_from = get_sold_from(lines, engine.get_source_for_warehouse)
	for line in lines:
		# A gift card comes by email: no place, no date.
		row = line.item_code not in cards and engine.get_source_for_warehouse(sold_from[line.name])
		if row:
			supply[line.name] = frappe._dict(
				label=engine.get_source_label(sold_from[line.name]),
				is_supplier=bool(row.get("is_supplier_source")),
				expected_date=cstr(line.delivery_date) if is_expected and sources.is_awaited(line) else None,
				purchase_orders=[],
				ready=None,
				warehouse=None,
				places={},
				line=line,
			)
	if not supply:
		return {}

	purchases = read_purchases(list(supply))
	reservations = read_reservations(sales_order, list(supply))
	packed = read_packed(list(supply))
	is_collected = is_gathered(sales_order)
	for name, held in supply.items():
		held.purchase_orders = sorted({row.parent for row in purchases.get(name, [])})
		if held.is_supplier:
			held.ready, held.places = read_arrived(
				held.line,
				purchases.get(name),
				reservations.get(name),
				packed.get(name),
				is_collected=is_collected,
			)
			held.warehouse = next(iter(held.places), None)
		del held["line"]
	return supply


def is_gathered(sales_order: str) -> bool:
	"""Whether the goods are brought together before they leave: at the pickup place, when its stock can receive them."""
	from commera.orders.neo_pickup import get_place

	fields = ["custom_is_store_pickup", "custom_store", "company"]
	order = frappe.db.get_value("Sales Order", sales_order, fields, as_dict=True)
	return bool(order and order.custom_is_store_pickup and get_place(order))


def read_purchases(line_names: list[str]) -> dict[str, list]:
	purchases = {}
	for row in frappe.get_all(
		"Purchase Order Item",
		filters={"sales_order_item": ["in", line_names], "docstatus": ["<", 2]},
		fields=["sales_order_item", "parent", "warehouse", "received_qty"],
	):
		purchases.setdefault(row.sales_order_item, []).append(row)
	return purchases


def read_reservations(sales_order: str, line_names: list[str]) -> dict[str, list]:
	reservations = {}
	for row in frappe.get_all(
		"Stock Reservation Entry",
		filters={
			"voucher_type": "Sales Order",
			"voucher_no": sales_order,
			"voucher_detail_no": ["in", line_names],
			"docstatus": 1,
			"status": OPEN_RESERVATION,
		},
		fields=["voucher_detail_no", "warehouse", "reserved_qty", "delivered_qty"],
	):
		reservations.setdefault(row.voucher_detail_no, []).append(row)
	return reservations


def read_packed(line_names: list[str]) -> dict[str, dict[str, float]]:
	"""By order line, {warehouse: units on a package or a pickup that has not left}."""
	packed: dict[str, dict[str, float]] = {}
	for row in frappe.get_all(
		"Delivery Note Item",
		filters={"so_detail": ["in", line_names], "docstatus": 0, "qty": [">", 0]},
		fields=["so_detail", "warehouse", "qty"],
	):
		places = packed.setdefault(row.so_detail, {})
		places[row.warehouse] = places.get(row.warehouse, 0) + flt(row.qty)
	return packed


def read_arrived(
	line,
	purchases: list | None,
	reservations: list | None,
	packed: dict | None = None,
	*,
	is_collected: bool = False,
) -> tuple[float, dict[str, float]]:
	"""(quantity still to ship that is there, {warehouse it leaves from: units}): the goods reserved for the line, else
	what its purchase orders received. With neither, nothing arrived: what the supplier holds is not here."""
	if reservations:
		left = {}
		for row in reservations:
			left[row.warehouse] = left.get(row.warehouse, 0) + flt(row.reserved_qty) - flt(row.delivered_qty)
	elif purchases:
		left = {}
		for row in purchases:
			left[row.warehouse] = left.get(row.warehouse, 0) + flt(row.received_qty)
		# What already left came out of what arrived.
		fullest = max(left, key=left.get)
		left[fullest] -= flt(line.delivered_qty)
	else:
		return 0, {}

	# What is packed is there, and no longer to take: the rest of the line may be in another warehouse, as when
	# a part of it was brought to a pickup place.
	for warehouse, qty in (packed or {}).items():
		left[warehouse if warehouse in left else max(left, key=left.get)] -= qty
	# More packed somewhere than arrived there came from the others.
	lacking = -sum(qty for qty in left.values() if qty < 0)
	for warehouse in sorted(left, key=left.get, reverse=True):
		moved = min(max(left[warehouse], 0), lacking)
		left[warehouse], lacking = max(left[warehouse], 0) - moved, lacking - moved
	fullest_first = sorted(left, key=left.get, reverse=True)
	# A package leaves from one warehouse. What the buyer collects is brought to the pickup place from all of them.
	places = {name: left[name] for name in (fullest_first if is_collected else fullest_first[:1])}
	return sum(places.values()) + sum((packed or {}).values()), places


def read_ship_warehouses(sales_order: str) -> dict[str, str]:
	return {name: held.warehouse for name, held in read_line_supply(sales_order).items() if held.warehouse}


def get_shippable(sales_order: str, remaining: dict[str, float]) -> dict[str, float]:
	"""`remaining` less what is still expected from the supplier; a line with nothing to ship is left out."""
	rows = split_waiting(sales_order, [{"so_detail": name, "qty": qty} for name, qty in remaining.items()])
	left = {row["so_detail"]: flt(row["qty"]) - flt(row.get("waiting")) for row in rows}
	return {name: qty for name, qty in left.items() if qty > 0}


def split_waiting(sales_order: str, unfulfilled: list[dict], supply: dict | None = None) -> list[dict]:
	"""Each unfulfilled row gets `waiting`: the units still expected from the supplier, which cannot ship."""
	supply = read_line_supply(sales_order) if supply is None else supply
	held = [row for row in unfulfilled if (supply.get(row["so_detail"]) or {}).get("is_supplier")]
	if not held:
		return unfulfilled

	names = [row["so_detail"] for row in held]
	ordered = {
		line.name: line
		for line in frappe.get_all(
			"Sales Order Item", filters={"name": ["in", names]}, fields=["name", "qty", "delivered_qty"]
		)
	}
	for row in held:
		line = ordered[row["so_detail"]]
		# Units already packed but not sent are spoken for.
		packed = max(flt(line.qty) - flt(row["qty"]) - flt(line.delivered_qty), 0)
		ready = max(flt(supply[row["so_detail"]].ready) - packed, 0)
		row["waiting"] = max(flt(row["qty"]) - ready, 0)
	return unfulfilled


def refuse_short_stock(delivery_note) -> None:
	"""Name each short line and what to do, in words a merchant can act on, before ERPNext refuses in its own.
	Same rule as the stock ledger (on hand, less what other orders reserved): nothing it ships is refused."""
	needed, names = {}, {}
	for row in [*delivery_note.items, *(delivery_note.get("packed_items") or [])]:
		if not row.warehouse or not frappe.db.get_value("Item", row.item_code, "is_stock_item", cache=True):
			continue
		if is_negative_stock_allowed(item_code=row.item_code):
			continue
		key = (row.item_code, row.warehouse)
		needed[key] = needed.get(key, 0) + flt(row.get("stock_qty") or row.qty)
		names[row.item_code] = row.item_name or row.item_code

	own_lines = {row.so_detail for row in delivery_note.items if row.so_detail}
	short = []
	for (item_code, warehouse), qty in needed.items():
		held = flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))
		reserved = read_reserved_elsewhere(item_code, warehouse, own_lines, qty)
		if qty - (held - reserved) <= 0.0001:
			continue
		short.append(
			_("{0}: {1} to ship, {2} in stock ({3}).").format(
				names[item_code], as_count(qty), as_count(held), read_stock_label(warehouse)
			)
		)
		if min(reserved, held) > 0:
			short.append(_("Reserved for other orders: {0}.").format(as_count(min(reserved, held))))

	if short:
		short.append(_("Receive the goods or correct the stock, then ship again."))
		frappe.throw(" ".join(short), NegativeStockError)


def read_reserved_elsewhere(item_code: str, warehouse: str, own_lines: set, qty: float) -> float:
	"""Units of this stock that this shipment of `qty` may not take: reserved for other order lines."""
	own = others = 0.0
	for row in frappe.get_all(
		"Stock Reservation Entry",
		filters={"item_code": item_code, "warehouse": warehouse, "docstatus": 1, "status": OPEN_RESERVATION},
		fields=["voucher_detail_no", "reserved_qty", "delivered_qty"],
	):
		left = flt(row.reserved_qty) - flt(row.delivered_qty)
		if row.voucher_detail_no in own_lines:
			own += left
		else:
			others += left
	return others + max(own - qty, 0)


def read_stock_label(warehouse: str) -> str:
	"""The name the order page gives this stock, else the warehouse's own."""
	engine = sources.get_engine()
	if engine and engine.get_source_for_warehouse(warehouse):
		return engine.get_source_label(warehouse)
	return frappe.db.get_value("Warehouse", warehouse, "warehouse_name", cache=True) or warehouse


def as_count(qty: float) -> str:
	return f"{flt(qty, 3):g}"
