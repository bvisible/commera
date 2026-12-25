# //// Neoffice — added file (no upstream equivalent)
"""What our pages say of an ordered line more than upstream's (sdk/orders.py): its stock, and the unit it was sold in."""

import frappe

from commera.webshop_catalog.quantities import describe_unit
from commera.webshop_catalog.sources import get_order_line_notes


def complete_lines(orders):
	lines = [line for order in orders for line in order["items"]]
	names = [line["line_id"] for line in lines]
	if not names:
		return
	notes = get_order_line_notes(names)
	units = dict(frappe.get_all("Sales Order Item", {"name": ("in", names)}, ["name", "uom"], as_list=True))
	for line in lines:
		if note := notes.get(line["line_id"]):
			line["source_note"] = note
		if sold_by := describe_unit(line["qty"], units.get(line["line_id"])):
			line["sold_by"] = sold_by
