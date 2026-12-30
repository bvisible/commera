# //// Neoffice — added file (no upstream equivalent)
"""The requests of the buyers, as the store reads them. A store on Neoffice receives the goods, writes the credit note and
gives the money back in the ERP's own returns window; elsewhere an accepted request writes upstream's draft return note."""

from importlib.util import find_spec

import frappe
from frappe import _
from frappe.utils import get_fullname
from frappe.utils.data import cstr, flt

from commera.orders import after_return, exchanges, return_requests, return_sheet
from commera.orders.delivery_dates import read_delivery_dates
from commera.orders.exchanges import AT_ONCE, EXCHANGE
from commera.orders.neo_lifecycle import name_as_sold
from commera.orders.packages import format_amount
from commera.orders.return_requests import (
	ACCEPTED,
	CANCELLED,
	CUSTOMER,
	DOCTYPE,
	LABEL_KEYS,
	LEAVES_FIELD,
	NO_LABEL,
	OPEN,
	RECEIVED,
	REFUND,
	REFUSED,
	REQUESTED,
	SHOP,
)
from commera.orders.return_window import get_last_return_date, get_return_period
from commera.orders.returns import make_return_note

DESK_WINDOW = "neoffice_theme.logistics.customer_return"
DESK_RECORD = "Customer Return"
CONDITION = "neo_return_condition"  # on a line of the return note: what the window says of the goods
WISHES = {EXCHANGE: "exchange", REFUND: "refund"}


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
	"""The orders with a request the store has to answer, to receive, or whose new item is still to send, as a subquery."""
	request, order = frappe.qb.DocType(DOCTYPE), frappe.qb.DocType("Sales Order")
	return (
		frappe.qb.from_(request)
		.left_join(order)
		.on(order.name == request.exchange_order)
		.select(request.sales_order)
		.where(request.status.isin(OPEN) | is_to_send(request, order))
	)


def waits_for_the_store(order):
	"""The orders of the « Returns » tab, as a condition: a request to answer or to receive, or a parcel that came back
	without a word."""
	asked = order.name.isin(build_open_orders_query())
	return asked | order.name.isin(return_sheet.build_orders_query())


def is_to_send(request, order):
	return (
		(request.status == RECEIVED)
		& (request.wish == EXCHANGE)
		& (order.docstatus == 1)
		& (order.per_delivered < 100)
		& (order.status != "Closed")
	)


def read_row_states(order_names: list[str]) -> dict[str, dict]:
	"""What the list says of an order whose buyer asks for a return. An unanswered request comes first."""
	if not order_names or not may_read():
		return {}
	request, order = frappe.qb.DocType(DOCTYPE), frappe.qb.DocType("Sales Order")
	rows = (
		frappe.qb.from_(request)
		.left_join(order)
		.on(order.name == request.exchange_order)
		.select(request.sales_order, request.status, request.wish)
		.where(request.sales_order.isin(order_names))
		.where(request.status.isin(OPEN) | is_to_send(request, order))
	).run(as_dict=True)
	back = {"key": "parcel_back", "label": _("Parcel back")}
	states = {cstr(row.order): back for row in return_sheet.read_returned_parcels(order_names)}
	for status in (ACCEPTED, RECEIVED, REQUESTED):
		states.update({cstr(row.sales_order): describe_state(row) for row in rows if row.status == status})
	return states


def describe_state(request) -> dict:
	exchanged = request.wish == EXCHANGE
	if request.status == RECEIVED:
		return {"key": "exchange_to_send", "label": _("Exchange to send")}
	if request.status == ACCEPTED:
		if exchanged:
			return {"key": "exchange_accepted", "label": _("Exchange accepted")}
		return {"key": "return_accepted", "label": _("Return accepted")}
	if exchanged:
		return {"key": "exchange_requested", "label": _("Exchange requested")}
	return {"key": "return_requested", "label": _("Return requested")}


def describe_requests(order_name: str) -> dict:
	"""The open requests of one order, newest first, and what the timeline says of all of them, then of the supplier."""
	after = after_return.describe_events(order_name)
	if not may_read():
		return {"open": [], "events": after}
	requests = return_requests.read_requests([order_name])
	if not requests:
		return {"open": [], "events": after}
	delivered = read_delivery_dates(order_name, list({request.delivery_note for request in requests}))
	may_answer = bool(frappe.has_permission(DOCTYPE, "write"))
	shown = [request for request in requests if request.status in OPEN or waits_to_be_sent(request)]
	order = frappe.get_doc("Sales Order", order_name) if shown else None
	return {
		"open": [
			describe_request(request, order, delivered.get(cstr(request.delivery_note)), may_answer)
			for request in shown
		],
		"events": [event for request in requests for event in describe_events(request)] + after,
	}


def waits_to_be_sent(request) -> bool:
	"""Or to be settled: the credit note of the first item was written without paying the new one."""
	exchange = request.exchange
	if request.status != RECEIVED or not (exchange and exchange["order"]):
		return False
	return not (exchange["is_sent"] and exchange["is_settled"])


def describe_request(request, order, delivered_at, may_answer: bool) -> dict:
	from commera.orders.return_papers import get_label_choices
	from commera.orders.return_sheet import find_packed

	packed = [kind for kind, _number in filter(None, [find_packed(request, SHOP)])]
	exchange = request.exchange
	asked = {(row["item_code"], row["wanted"]): row for row in exchange["items"]} if exchange else {}
	names = name_as_sold([line.item_code for line in request.lines])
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
				"title": names.get(line.item_code) or line.item_name,
				"qty": flt(line.qty),
				"reason": line.reason and _(line.reason),
				"exchange": describe_line(
					asked.get((cstr(line.item_code), cstr(line.exchange_item or line.item_code)))
				),
			}
			for line in request.lines
		],
		"wish": WISHES.get(request.wish, "refund"),
		"paid_by": "shop" if request.paid_by == SHOP else "customer",
		"label_kind": LABEL_KEYS.get(get_shown_label(request), "none"),
		"label_choices": [LABEL_KEYS[kind] for kind in dict.fromkeys([*packed, *get_label_choices()])],
		"buyer_label_kind": LABEL_KEYS[return_requests.choose_label_kind(request, CUSTOMER)],
		"label_error": request.label_error or None,
		"send_back_by": request.send_back_by,
		"can_exchange": request.wish == EXCHANGE or exchanges.is_offered_by_the_store(request, order),
		"exchange_leaves": "at_once" if get_shown_leaves(request) == AT_ONCE else "after",
		"exchange": describe_exchange(exchange),
		"steps": describe_steps(request),
		"desk_record": read_desk_record(request),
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


def describe_line(row: dict | None) -> dict | None:
	return {key: row[key] for key in ("from_label", "to_label", "is_same", "stock")} if row else None


def describe_exchange(exchange: dict | None) -> dict | None:
	if not exchange or not exchange["order"]:
		return None
	return {
		"order": exchange["order"],
		"is_reserved": not exchange["is_sent"],
		"is_settled": exchange["is_settled"],
		"shipped_on": exchange["shipped_on"],
	}


def get_shown_label(request) -> str:
	"""Before the answer, the label the store gives when it says yes and nothing else."""
	if request.status != REQUESTED:
		return request.label_kind or NO_LABEL
	return return_requests.choose_label_kind(request, request.paid_by)


def get_shown_leaves(request) -> str | None:
	return request.exchange_leaves or frappe.get_cached_doc("Commera Settings").get(LEAVES_FIELD)


def describe_steps(request) -> list[dict]:
	"""Asked, accepted, back, and sent for an exchange. A step not reached has no date."""
	steps = [
		{"key": "asked", "on": request.creation, "note": ""},
		{"key": "accepted", "on": request.answered_on, "note": ""},
		{"key": "back", "on": request.received_on, "note": say_condition(request)},
	]
	if request.exchange:
		steps.append({"key": "sent", "on": request.exchange["shipped_on"], "note": ""})
	return steps


def say_condition(request) -> str:
	"""What the returns window did with the goods."""
	if not request.return_delivery_note or not frappe.get_meta("Delivery Note Item").has_field(CONDITION):
		return ""
	lines = {
		"parent": request.return_delivery_note,
		"dn_detail": ["in", [line.dn_detail for line in request.lines]],
	}
	conditions = set(frappe.get_all("Delivery Note Item", lines, pluck=CONDITION))
	if conditions == {"Damaged"}:
		return _("Set aside, damaged")
	return _("Back in stock") if conditions == {"Resellable"} else ""


def read_desk_record(request) -> str | None:
	"""The record of the returns window, for « See the return »."""
	if not request.return_delivery_note or not has_desk_window() or not frappe.has_permission(DESK_RECORD):
		return None
	return frappe.db.get_value(DESK_RECORD, {"return_document": request.return_delivery_note})


def describe_events(request) -> list[dict]:
	person = request.customer_name or request.customer
	answerer = get_fullname(request.answered_by) if request.answered_by else ""
	exchanged = request.wish == EXCHANGE
	asked = _("{0} asked for an exchange") if exchanged else _("{0} asked for a return")
	rows = [("asked", request.creation, asked.format(person), "lucide-rotate-ccw")]
	if request.answered_on:
		rows.append(
			("answered", request.answered_on, say_answer(request).format(answerer), "lucide-message-square")
		)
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


def say_answer(request) -> str:
	if request.wish == EXCHANGE:
		return _("{0} refused the exchange") if request.status == REFUSED else _("{0} accepted the exchange")
	return _("{0} refused the return") if request.status == REFUSED else _("{0} accepted the return")


def answer(name: str, accepted: bool, word: str | None = None, **offered):
	"""`offered`: see return_requests.answer_request. The caller has checked that this account may answer."""
	is_first_yes = accepted and frappe.db.get_value(DOCTYPE, name, "status") == REQUESTED
	request = return_requests.answer_request(name, accepted, word, **offered)
	if is_first_yes and not goes_to_the_window([row.item_code for row in request.items]):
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
