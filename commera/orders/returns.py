# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cstr, flt

from commera.compat import make_delivery_return  # //// Neoffice — see make_return_note
from commera.core import latest_committed_reads, system_user_session
from commera.order_access import is_shoppers_order
from commera.orders import return_requests  # //// Neoffice — what a buyer asked to send back holds its units
from commera.orders.delivery_dates import read_delivery_dates
from commera.orders.return_window import (
	get_last_return_date,
	get_return_period,
	group_return_windows,
	is_window_open,
)
from commera.utils import validate_document_access


def return_items(sales_order_id: str, items: list | str) -> dict:
	order = validate_document_access("Sales Order", sales_order_id)
	# //// Neoffice — upstream wrote a draft return note as soon as a buyer asked: the buyer asks, the store answers.
	if is_shoppers_order(order) and not frappe.has_permission("Delivery Note", ptype="create"):
		return_requests.create_requests(sales_order_id, items)
		return {"success": True}
	# //// Neoffice — the staff's own path keeps upstream's draft note.
	# Accounts User holds read on every Sales Order but no create on Delivery Note, which this inserts.
	frappe.has_permission("Delivery Note", ptype="create", throw=True)

	# //// Neoffice — `allocate_return` is upstream's own check, shared with a buyer's request (return_requests.py)
	allocations = allocate_return(sales_order_id, items)
	with system_user_session():
		# //// Neoffice — Frappe 15 has no `frappe.get_docs`: the notes are locked by their rows, then ERPNext maps each.
		originals = frappe.db.get_values(
			"Delivery Note",
			{"name": ["in", list(allocations)], "docstatus": 1, "is_return": 0},
			"name",
			order_by="name asc",
			pluck=True,
			for_update=True,
		)
		if len(originals) != len(allocations):
			frappe.throw(_("This item cannot be returned online. Contact the store."))
		for original in originals:
			# //// Neoffice — see make_return_note
			make_return_note(original, allocations[original]).insert(ignore_permissions=True)
	return {"success": True}


def allocate_return(sales_order_id: str, items: list | str) -> dict:
	"""//// Neoffice — which lines of which parcel the units come from: {delivery note: {line: the item asked, its qty}}.
	The order's row stays locked, so two requests at once cannot take the same units."""
	items = frappe.parse_json(items)
	if not isinstance(items, list) or not all(
		isinstance(item, dict) and isinstance(item.get("item_code"), str) for item in items
	):
		frappe.throw(_("Items to return must be a list of objects."))

	with latest_committed_reads():
		frappe.db.get_value("Sales Order", sales_order_id, "name", for_update=True)
		rows = return_rows(sales_order_id, for_update=True)
	if not any(is_window_open(row.last_return_date) for row in rows):
		frappe.throw(_("This order is not delivered yet or its return period has expired."))
	available = remaining_lines(rows)
	allocations = {}
	if not items or len({item.get("item_code") for item in items}) != len(items):
		frappe.throw(_("Select each item to return once."))
	for item in items:
		code = item.get("item_code")
		lines = available.get(code)
		if not lines:
			# //// Neoffice — asked for already, and not back yet: "already been returned" would be untrue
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
		remaining = get_return_qty(frappe._dict(qty=total, item_code=code), item.get("qty"))
		for row, qty in lines:
			take = min(qty, remaining)
			allocations.setdefault(row.parent, {})[row.name] = {**item, "qty": take}
			remaining -= take
			if remaining <= 0:
				break
	return allocations  # //// Neoffice — upstream goes on to write the notes here: see return_items


def return_rows(order_name, *, return_period: int | None = None, for_update=False):
	"""The order's Delivery Note lines, each delivered one with the last day it can be returned."""
	if return_period is None:
		return_period = get_return_period()
	rows = frappe.db.get_values(
		"Delivery Note Item",
		{"against_sales_order": order_name, "parenttype": "Delivery Note", "docstatus": ["<", 2]},
		# //// Neoffice — `rate` and `uom`: see is_ambiguous
		["name", "parent", "docstatus", "item_code", "qty", "so_detail", "dn_detail", "rate", "uom"],
		as_dict=True,
		order_by="creation asc, idx asc, name asc",
		for_update=for_update,
	)

	outbound = {row.parent for row in rows if row.docstatus == 1 and row.qty > 0}
	if not outbound:
		return rows
	delivery_dates = read_delivery_dates(order_name, list(outbound), for_update=for_update)
	for row in rows:
		row.last_return_date = get_last_return_date(delivery_dates.get(cstr(row.parent)), return_period)
	# //// Neoffice — the units a buyer asked to send back wait like those of a draft return note
	return [*rows, *return_requests.read_pending_rows(order_name)]


def remaining_lines(rows, *, include_closed=False):
	"""Allocate only unambiguous SKUs. A pending request must settle before another for that SKU.
	Units whose window closes first come first, so a return leaves the shopper the later ones."""
	returned = {}
	blocked = set()
	outbound = {}
	for row in rows:
		if row.qty < 0:
			if not row.docstatus or not row.dn_detail:
				blocked.add(row.item_code)
			returned[row.dn_detail] = returned.get(row.dn_detail, 0) - row.qty
		elif row.docstatus == 1 and row.qty > 0:
			outbound.setdefault(row.item_code, []).append(row)

	available = {}
	for code, lines in outbound.items():
		if code in blocked or is_ambiguous(lines):  # //// Neoffice
			continue
		for line in lines:
			if not line.last_return_date or not (include_closed or is_window_open(line.last_return_date)):
				continue
			qty = line.qty - returned.get(line.name, 0)
			if qty > 0:
				available.setdefault(code, []).append((line, qty))
	for lines in available.values():
		lines.sort(key=lambda entry: entry[0].last_return_date)
	return available


def is_ambiguous(lines) -> bool:
	"""//// Neoffice — upstream refuses every item that stands on two lines of the order. Two lines sold at the same
	price give back the same money whichever is returned: only a gift or another price needs the store."""
	return (
		len({line.so_detail for line in lines}) > 1
		and len({(flt(line.rate), line.uom) for line in lines}) > 1
	)


def read_return_windows(order_name, return_period: int | None = None) -> list[dict]:
	rows = return_rows(order_name, return_period=return_period)
	return group_return_windows(remaining_lines(rows, include_closed=True))


def eligible_quantities(rows):
	return {code: sum(qty for _, qty in lines) for code, lines in remaining_lines(rows).items()}


# //// Neoffice — ERPNext's own return mapping keeps the unit, the batch and the serials of each line; upstream
# copies the delivery note by hand. Which lines, and how many of each, is upstream's (`allocations`).
def make_return_note(delivery_note: str, allocated: dict):
	return_note = make_delivery_return(delivery_note)
	return_note.items = [row for row in return_note.items if row.dn_detail in allocated]
	for index, row in enumerate(return_note.items, start=1):
		line = allocated[row.dn_detail]
		row.idx = index
		row.qty = -flt(line["qty"])
		row.custom_reason_for_return = line.get("reason")
		row.custom_return_remarks = line.get("comment")
	return return_note


def get_return_qty(delivered_item, requested_qty) -> float:
	if requested_qty in (None, ""):
		return flt(delivered_item.qty)
	if not 0 < flt(requested_qty) <= flt(delivered_item.qty) or not flt(requested_qty).is_integer():
		frappe.throw(
			_("Return between 1 and {0} of {1}.").format(
				f"{flt(delivered_item.qty):g}", delivered_item.item_code
			)
		)
	return flt(requested_qty)


def get_returned_items_map(sales_order_id: str) -> dict:
	return get_return_state(validate_document_access("Sales Order", sales_order_id))


def get_return_state(sales_order) -> dict:
	"""Which of the order's items are returned or being returned. The caller has checked access."""
	sales_order_id = sales_order.name
	pricing_rules = sales_order.get("pricing_rules") or []
	rule_names = list({pr.pricing_rule for pr in pricing_rules if pr.pricing_rule})
	free_by_rule = (
		dict(
			frappe.get_all(
				"Pricing Rule",
				filters={"name": ["in", rule_names]},
				fields=["name", "free_item"],
				as_list=True,
			)
		)
		if rule_names
		else {}
	)
	free_items_map = {
		pr.item_code: free_by_rule[pr.pricing_rule]
		for pr in pricing_rules
		if free_by_rule.get(pr.pricing_rule)
	}
	rows = return_rows(sales_order_id)
	ordered = {}
	for row in sales_order.items:
		ordered[row.item_code] = ordered.get(row.item_code, 0) + flt(row.qty)
	returned = {}
	pending = set()
	for row in rows:
		if row.qty >= 0:
			continue
		if row.docstatus == 0:
			pending.add(row.item_code)
		else:
			returned[row.item_code] = returned.get(row.item_code, 0) - row.qty

	returned_item_codes = [code for code, qty in ordered.items() if returned.get(code, 0) >= qty]
	is_fully_returned = bool(ordered) and len(returned_item_codes) == len(ordered)
	partially_returned = bool(returned) and not is_fully_returned

	return {
		"returned_items": returned_item_codes,
		"returned_items_in_draft": sorted(pending),
		"eligible": eligible_quantities(rows),
		"is_fully_returned": is_fully_returned,
		"free_items_map": free_items_map,
		"partially_returned": partially_returned,
	}
