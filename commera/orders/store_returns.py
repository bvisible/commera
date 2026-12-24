# //// Neoffice — added file (no upstream equivalent)
"""The requests of the buyers, as the store reads them. A store on Neoffice receives the goods, writes the credit note and
gives the money back in the ERP's own returns window; elsewhere an accepted request writes upstream's draft return note."""

from importlib.util import find_spec

import frappe
from frappe import _
from frappe.utils import get_fullname
from frappe.utils.data import cstr, flt

from commera.orders import return_requests
from commera.orders.delivery_dates import read_delivery_dates
from commera.orders.packages import format_amount
from commera.orders.return_requests import ACCEPTED, CANCELLED, DOCTYPE, OPEN, RECEIVED, REFUSED, REQUESTED
from commera.orders.return_window import get_last_return_date, get_return_period
from commera.orders.returns import make_return_note

DESK_WINDOW = "neoffice_theme.logistics.customer_return"


def has_desk_window() -> bool:
	"""Whether the ERP's returns window is on this site."""
	return "neoffice_theme" in frappe.get_installed_apps() and find_spec(DESK_WINDOW) is not None


def goes_to_the_window(item_codes) -> bool:
	"""It takes back what the stock keeps, by the piece: anything else goes the other way, as a draft note."""
	codes = list(set(item_codes))
	kept = {"name": ["in", codes], "is_stock_item": 1, "has_batch_no": 0, "has_serial_no": 0}
	return has_desk_window() and frappe.db.count("Item", kept) == len(codes)


def may_receive(item_codes) -> bool:
	"""That window writes a return note as whoever opens it: nobody is sent there to be refused."""
	may = all(frappe.has_permission("Delivery Note", ptype) for ptype in ("create", "submit"))
	return may and goes_to_the_window(item_codes)


def may_read() -> bool:
	return bool(frappe.has_permission(DOCTYPE, "read"))


def build_open_orders_query():
	"""The orders with a request the store has to answer or to receive, as a subquery."""
	request = frappe.qb.DocType(DOCTYPE)
	return frappe.qb.from_(request).select(request.sales_order).where(request.status.isin(OPEN))


def read_row_states(order_names: list[str]) -> dict[str, dict]:
	"""What the list says of an order whose buyer asks for a return. An unanswered request comes first."""
	if not order_names or not may_read():
		return {}
	labels = {
		ACCEPTED: {"key": "return_accepted", "label": _("Return accepted")},
		REQUESTED: {"key": "return_requested", "label": _("Return requested")},
	}
	rows = frappe.get_all(
		DOCTYPE,
		filters={"sales_order": ["in", order_names], "status": ["in", OPEN]},
		fields=["sales_order", "status"],
	)
	states = {}
	for status in (ACCEPTED, REQUESTED):
		states.update({cstr(row.sales_order): labels[status] for row in rows if row.status == status})
	return states


def describe_requests(order_name: str) -> dict:
	"""The open requests of one order, newest first, and what the timeline says of all of them."""
	if not may_read():
		return {"open": [], "events": []}
	requests = return_requests.read_requests([order_name])
	if not requests:
		return {"open": [], "events": []}
	delivered = read_delivery_dates(order_name, list({request.delivery_note for request in requests}))
	may_answer = bool(frappe.has_permission(DOCTYPE, "write"))
	return {
		"open": [
			describe_request(request, delivered.get(cstr(request.delivery_note)), may_answer)
			for request in requests
			if request.status in OPEN
		],
		"events": [event for request in requests for event in describe_events(request)],
	}


def describe_request(request, delivered_at, may_answer: bool) -> dict:
	return {
		"name": request.name,
		"status": request.status.lower(),
		"person": request.customer_name or request.customer,
		"asked_on": request.creation,
		"word": request.word,
		"photos": request.photos,
		"lines": [
			{
				"so_detail": line.so_detail,
				"item_code": line.item_code,
				"title": line.item_name,
				"qty": flt(line.qty),
				"reason": line.reason and _(line.reason),
			}
			for line in request.lines
		],
		"amount": flt(request.amount),
		"currency": request.currency,
		"answered_on": request.answered_on,
		"answered_by": get_fullname(request.answered_by) if request.answered_by else None,
		"delivery_note": request.delivery_note,
		"delivered_on": delivered_at,
		"last_return_date": get_last_return_date(delivered_at, get_return_period()),
		"may_answer": may_answer,
		"in_desk": may_receive([line.item_code for line in request.lines]),
	}


def describe_events(request) -> list[dict]:
	person = request.customer_name or request.customer
	answerer = get_fullname(request.answered_by) if request.answered_by else ""
	rows = [("asked", request.creation, _("{0} asked for a return").format(person), "lucide-rotate-ccw")]
	if request.answered_on:
		text = _("{0} refused the return") if request.status == REFUSED else _("{0} accepted the return")
		rows.append(("answered", request.answered_on, text.format(answerer), "lucide-message-square"))
	if request.status == CANCELLED:
		rows.append(
			("cancelled", request.modified, _("{0} cancelled their return").format(person), "lucide-x")
		)
	if request.status == RECEIVED:
		rows.append(("received", request.received_on, _("The return came back"), "lucide-package-check"))
	events = [
		{"id": f"return:{request.name}:{key}", "at": cstr(at), "text": text, "icon": icon, "detail": None}
		for key, at, text, icon in rows
	]
	if request.status == RECEIVED and request.money["owed"]:
		owed = format_amount(request.money["owed"], request.currency)
		kept, back = _("Kept as credit", context="Invoice"), _("To be refunded", context="Invoice")
		events[-1]["detail"] = f"{kept if request.money['kept'] else back} · {owed}"
	return events


def answer(name: str, accepted: bool, word: str | None = None):
	"""The caller has checked that this account may answer."""
	request = return_requests.answer_request(name, accepted, word)
	if accepted and not goes_to_the_window([row.item_code for row in request.items]):
		write_draft_note(request)
	return request


def write_draft_note(request):
	"""Upstream's own way, where the ERP has no returns window: the draft note, to submit once the goods are back."""
	frappe.has_permission("Delivery Note", ptype="create", throw=True)
	lines = {
		row.dn_detail: {"qty": row.qty, "reason": row.reason, "comment": request.word}
		for row in request.items
	}
	original = frappe.get_doc("Delivery Note", request.delivery_note)
	make_return_note(original, lines, request.sales_order).insert()
