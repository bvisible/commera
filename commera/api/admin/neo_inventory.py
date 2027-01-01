# //// Neoffice — added file (no upstream equivalent)
"""The stock of a product, place by place."""

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils.data import cstr, flt

from commera.api.admin import inventory as upstream
from commera.platform import store_config
from commera.webshop_catalog import sources
from commera.webshop_catalog.stock import get_store_warehouses


def add_source_columns(rows: list[dict]) -> bool:
	"""Beside the store's stock: the supplier's, what was ordered from it, what can be sold."""
	if not sources.get_engine():
		return False
	if not rows:
		return True
	held = read_held_for_other_lines([row["item_code"] for row in rows])
	bin_dt = frappe.qb.DocType("Bin")
	ordered = dict(
		frappe.qb.from_(bin_dt)
		.select(bin_dt.item_code, Sum(bin_dt.ordered_qty))
		.where(bin_dt.item_code.isin([row["item_code"] for row in rows]))
		.groupby(bin_dt.item_code)
		.run()
	)
	for row in rows:
		row.update(
			sources.get_stock_columns(cstr(row["item_code"])), on_order=flt(ordered.get(row["item_code"]))
		)
		# goods held for another stock's line are not available to anyone else.
		if reserved := held.get(row["item_code"]):
			row["committed"] = flt(row.get("committed")) + flt(reserved)
	return True


def read_held_for_other_lines(item_codes: list[str]) -> dict[str, float]:
	"""What the store holds for order lines of another stock (received from a supplier):
	Bin.reserved_qty counts those where the line is written, not where the goods are."""
	sre = frappe.qb.DocType("Stock Reservation Entry")
	line = frappe.qb.DocType("Sales Order Item")
	# the store's warehouses, a group included.
	warehouses = get_store_warehouses(store_config.get_ecommerce_warehouse()) or [""]
	return dict(
		frappe.qb.from_(sre)
		.inner_join(line)
		.on(line.name == sre.voucher_detail_no)
		.select(sre.item_code, Sum(sre.reserved_qty - sre.delivered_qty))
		.where(
			(sre.docstatus == 1)
			& (sre.voucher_type == "Sales Order")
			& sre.status.notin(["Delivered", "Cancelled"])
			& sre.warehouse.isin(warehouses)
			& line.warehouse.notin(warehouses)
			& sre.item_code.isin(item_codes)
		)
		.groupby(sre.item_code)
		.run()
	)


def get_store_quantity(item_code: str, warehouses: list[str]) -> float:
	"""What the store holds of one item: its stock summed over its warehouses."""
	bin_dt = frappe.qb.DocType("Bin")
	return flt(
		frappe.qb.from_(bin_dt)
		.select(Sum(bin_dt.actual_qty))
		.where((bin_dt.item_code == item_code) & bin_dt.warehouse.isin(warehouses))
		.run()[0][0]
	)
