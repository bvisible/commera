# //// Neoffice — added file (no upstream equivalent)
"""What our pages say of an ordered line more than upstream's (sdk/orders.py): its stock, and the unit it was sold in."""

from commera.webshop_catalog.quantities import describe_unit
from commera.webshop_catalog.sources import get_order_line_notes


def complete_lines(orders, ordered: list):
	"""`ordered`: the lines as the base holds them."""
	lines = [line for order in orders for line in order["items"]]
	notes = get_order_line_notes([line["line_id"] for line in lines])
	units = {line.name: line.uom for line in ordered}
	for line in lines:
		if note := notes.get(line["line_id"]):
			line["source_note"] = note
		if sold_by := describe_unit(line["qty"], units.get(line["line_id"])):
			line["sold_by"] = sold_by
