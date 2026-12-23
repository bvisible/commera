# //// Neoffice — added file (no upstream equivalent)
"""A package of the shop takes by itself the serial numbers of what it ships when there is nothing to choose: a used unit
has only one. Where others could leave, ERPNext asks for them as before."""

import frappe
from frappe.utils import cint, flt

from commera.sdk import STORE_ORDER_TYPE


def take_only_serials(note) -> None:
	if note.is_return:
		return
	rows = [
		row
		for row in note.items
		if row.against_sales_order and not row.serial_no and not row.serial_and_batch_bundle
	]
	tracked = set(get_names("Item", {row.item_code for row in rows}, has_serial_no=1))
	rows = [row for row in rows if row.item_code in tracked]
	orders = set(
		get_names("Sales Order", {row.against_sales_order for row in rows}, order_type=STORE_ORDER_TYPE)
	)
	for row in rows:
		if row.against_sales_order not in orders:
			continue
		there = {"item_code": row.item_code, "warehouse": row.warehouse, "status": "Active"}
		serials = frappe.get_all("Serial No", filters=there, pluck="name", limit=cint(row.stock_qty) + 1)
		if serials and len(serials) == flt(row.stock_qty):
			row.update({"use_serial_batch_fields": 1, "serial_no": "\n".join(serials)})


def get_names(doctype: str, names: set, **filters) -> list:
	if not names:
		return []
	return frappe.get_all(doctype, filters={"name": ["in", list(names)], **filters}, pluck="name")
