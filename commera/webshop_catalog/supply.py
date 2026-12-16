# //// Neoffice — added file (no upstream equivalent)
"""What an order line held by a supplier's stock can ship today: only what has arrived for it."""

import frappe
from frappe.utils import cstr, flt

from commera.webshop_catalog import sources

OPEN_RESERVATION = ["not in", ["Delivered", "Cancelled"]]


def read_line_supply(sales_order: str) -> dict[str, frappe._dict]:
	"""By order line name, for the lines a listed source holds: its name, the date written on the order, the
	purchase orders placed for it and, for a supplier's, what arrived (`ready`) and where (`warehouse`)."""
	engine = sources.get_engine()
	if not engine:
		return {}

	supply = {}
	for line in frappe.get_all(
		"Sales Order Item",
		filters={"parent": sales_order, "parenttype": "Sales Order"},
		fields=["name", "item_code", "warehouse", "delivery_date", "delivered_qty"],
	):
		row = engine.get_source_for_warehouse(line.warehouse)
		if row:
			supply[line.name] = frappe._dict(
				label=engine.get_source_label(line.warehouse),
				is_supplier=bool(row.get("is_supplier_source")),
				expected_date=cstr(line.delivery_date) or None,
				purchase_orders=[],
				ready=None,
				warehouse=None,
				line=line,
			)
	if not supply:
		return {}

	purchases = read_purchases(list(supply))
	reservations = read_reservations(sales_order, list(supply))
	for name, held in supply.items():
		held.purchase_orders = sorted({row.parent for row in purchases.get(name, [])})
		if held.is_supplier:
			held.ready, held.warehouse = read_arrived(held.line, purchases.get(name), reservations.get(name))
		del held["line"]
	return supply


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


def read_arrived(line, purchases: list | None, reservations: list | None) -> tuple[float, str]:
	"""(quantity still to ship that is there, its warehouse): the goods reserved for the line, else what its
	purchase orders received, else, with no purchase order, what the supplier's warehouse holds itself."""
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
		held = frappe.db.get_value(
			"Bin", {"item_code": line.item_code, "warehouse": line.warehouse}, "actual_qty"
		)
		left = {line.warehouse: flt(held)}

	warehouse = max(left, key=left.get)
	return max(left[warehouse], 0), warehouse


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
