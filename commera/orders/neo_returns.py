# //// Neoffice — added file (no upstream equivalent)
"""On which line of the order a returned quantity falls, when the same product was bought on several, and which part of
the order's discount its return note takes."""

import frappe
from frappe import _
from frappe.utils import cstr, flt

from commera.orders import returns as upstream
from commera.orders.return_window import is_window_open
from commera.platform.db import latest_committed_reads


def allocate_return(sales_order_id: str, items: list | str) -> dict:
	"""Which lines of which parcel the units come from: {delivery note: {line: the item asked, its qty}}.
	The order's row stays locked, so two requests at once cannot take the same units."""
	items = frappe.parse_json(items)
	if not isinstance(items, list) or not all(
		isinstance(item, dict) and isinstance(item.get("item_code"), str) for item in items
	):
		frappe.throw(_("Items to return must be a list of objects."))

	with latest_committed_reads():
		frappe.db.get_value("Sales Order", sales_order_id, "name", for_update=True)
		rows = upstream.return_rows(sales_order_id, for_update=True)
	if not any(is_window_open(row.last_return_date) for row in rows):
		frappe.throw(_("This order is not delivered yet or its return period has expired."))
	available = upstream.remaining_lines(rows)
	allocations = {}
	if not items or len({item.get("item_code") for item in items}) != len(items):
		frappe.throw(_("Select each item to return once."))
	for item in items:
		code = item.get("item_code")
		lines = available.get(code)
		if not lines:
			# asked for already, and not back yet: "already been returned" would be untrue
			if any(row.item_code == code and row.get("return_request") for row in rows):
				frappe.throw(_("A return of this item is already under way."))
			if any(row.item_code == code and row.qty < 0 for row in rows):
				frappe.throw(_("Some of these items have already been returned."))
			deadlines = [
				row.last_return_date for row in rows if row.item_code == code and row.last_return_date
			]
			if deadlines and not is_window_open(max(deadlines)):
				frappe.throw(_("The return period for this item has expired."))
			frappe.throw(_("This item cannot be returned online. Contact the store."))

		total = sum(qty for _, qty in lines)
		remaining = upstream.get_return_qty(frappe._dict(qty=total, item_code=code), item.get("qty"))
		for row, qty in lines:
			take = min(qty, remaining)
			allocations.setdefault(row.parent, {})[row.name] = {**item, "qty": take}
			remaining = flt(remaining - take, 9)  # 2 - 1.4 - 0.6 leaves a trace: an empty line on the note
			if remaining <= 0:
				break
	return allocations  # upstream goes on to write the notes here: see return_items


def add_arrivals(order_name: str, names: set, delivery_dates: dict) -> dict:
	from commera.orders.return_sheet import read_arrivals

	return (
		read_arrivals(order_name, [name for name in names if cstr(name) not in delivery_dates])
		| delivery_dates
	)


def waits_for_a_request(order_name: str) -> bool:
	"""Some units of an item can still come back, once the request under way for the others is settled: one at a time."""
	rows = upstream.return_rows(order_name)
	asked = {row.dn_detail: row.item_code for row in rows if row.get("return_request")}
	if not asked:
		return False
	settled = []
	for row in rows:
		if row.get("return_request"):
			# as if it were settled already: its units are gone, and its item no longer waits
			settled.append(frappe._dict(row, docstatus=1))
		elif row.docstatus or row.qty > 0 or row.dn_detail not in asked:
			settled.append(row)  # not the draft note an accepted request has written: the same units
	return any(code in asked.values() for code in upstream.remaining_lines(settled))


def share_the_discount(return_note, original, with_delivery=False):
	"""In place of upstream's share_order_discount, for a note whose lines are chosen and whose charges are off, or given
	back `with_delivery`. A gift card kept with the discounts may have paid the delivery too, which does not come back: its
	share would be above the goods, which ERPNext refuses. The credit note counts it the same way, and the last return
	takes what is left."""
	from commera.discounts.allocations import get_allocations
	from commera.orders import neo_delivery_note  # both load this package

	if flt(original.discount_amount) > flt(original.get("custom_code_order_discount")) or get_allocations(
		return_note
	):
		# ERPNext refuses the whole of it on a part of the goods. A code's share is counted when the note is saved.
		return_note.additional_discount_percentage = 0
		return_note.discount_amount = return_note.custom_code_order_discount = 0
	return_note.run_method("calculate_taxes_and_totals")
	neo_delivery_note.leave_the_delivery_discount(return_note, original, with_delivery)


def is_ambiguous(lines) -> bool:
	"""Upstream refuses every item that stands on two lines of the order. Two lines sold at the same
	price give back the same money whichever is returned: only a gift or another price needs the store."""
	return (
		len({line.so_detail for line in lines}) > 1
		and len({(flt(line.rate), line.uom) for line in lines}) > 1
	)
