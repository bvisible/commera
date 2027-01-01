# //// Neoffice — added file (no upstream equivalent)
"""The papers slipped into a parcel (orders/return_sheet.py): the packing slip, the return sheet and its label; and the parcel
that comes back by that label before its buyer has asked for anything."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.api.admin.swiss_post import may_order_labels
from commera.orders import return_sheet
from commera.platform.db import retry_on_deadlock

MAX_PARCELS = 100
PAPERS = {"both": (True, True), "slip": (True, False), "sheet": (False, True)}


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def prepare_sheets(delivery_notes: list | str) -> dict:
	"""{"refusals": [why a parcel has no label, …]}, with their orders when several parcels are printed. To call before
	print_papers, which writes nothing: it makes the label of each parcel that has none. A label costs nothing until its parcel
	is posted. Who may not order one prints all the same: the packing slip, and a sheet with the address."""
	names, refused = read_names(delivery_notes), {}
	for name in names:
		frappe.has_permission("Delivery Note", doc=name, ptype="read", throw=True)
		if unlabelled := return_sheet.prepare(name, may_order_labels(name)):
			order, reason = unlabelled
			refused.setdefault(reason, []).append(order)
	if len(names) == 1:
		return {"refusals": list(refused)}
	return {
		"refusals": [f"{', '.join(dict.fromkeys(orders))}: {reason}" for reason, orders in refused.items()]
	}


@frappe.whitelist()
def print_papers(delivery_notes: list | str, papers: str = "both") -> None:
	"""One PDF, shown by the browser, ready to print."""
	names = read_names(delivery_notes)
	for name in names:
		frappe.has_permission("Delivery Note", doc=name, ptype="read", throw=True)
	if papers not in PAPERS:
		frappe.throw(_("{0} is not a choice.").format(cstr(papers)))
	with_slip, with_sheet = PAPERS[papers]
	answer(f"{names[0]}.pdf", return_sheet.draw(names, with_slip, with_sheet))


@frappe.whitelist()
def preview_sheet(trial: bool | int = 0) -> None:
	"""The sheet as the settings make it. `trial`: with the frame its label falls in."""
	frappe.has_permission("Commera Settings", ptype="read", throw=True)
	answer("return-sheet.pdf", return_sheet.draw_sample(bool(cint(trial))))


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def note_parcel_back(sales_order: str, number: str, again: bool | int = 0) -> dict:
	"""{"delivery_note", "is_received", "is_left"}: the parcel written as back, else why nothing was. `again`: more of a parcel
	already received came back."""
	require_order_right(sales_order)
	return return_sheet.note_parcel_back(cstr(sales_order), cstr(number), bool(cint(again)))


@frappe.whitelist(methods=["POST"])
def forget_parcel_back(sales_order: str, delivery_note: str) -> None:
	require_order_right(sales_order)
	return_sheet.forget_parcel_back(cstr(sales_order), cstr(delivery_note))


def require_order_right(sales_order: str) -> None:
	frappe.has_permission("Sales Order", ptype="read", doc=cstr(sales_order), throw=True)
	frappe.has_permission("Delivery Note", ptype="write", throw=True)


def read_names(delivery_notes: list | str) -> list[str]:
	names = frappe.parse_json(delivery_notes)
	names = list(dict.fromkeys(cstr(name) for name in names)) if isinstance(names, list) else []
	if not 1 <= len(names) <= MAX_PARCELS:
		frappe.throw(_("Choose between 1 and {0} parcels.").format(MAX_PARCELS))
	return names


def answer(filename: str, content: bytes) -> None:
	frappe.local.response.filename = filename
	frappe.local.response.filecontent = content
	frappe.local.response.type = "download"
	frappe.local.response.display_content_as = "inline"
