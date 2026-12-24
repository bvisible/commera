# //// Neoffice — added file (no upstream equivalent): the account's pages « Invoices » and « Deliveries ».
"""What the account's invoice and delivery pages draw. Who may read a paper: commera/account_papers.py."""

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count
from frappe.utils import cint, cstr, flt, getdate
from pypika import Order

from commera import account_papers
from commera.account_papers import (
	CENT,
	DELIVERY,
	INVOICE,
	MAX_SCAN,
	ORDER_FIELDS,
	get_amount_due,
	get_pdf_url,
	is_past,
	read_kept_credit,
	read_refunded_notes,
)
from commera.invoice_payments import get_credited, get_overdue, get_pay_urls
from commera.localization import url
from commera.localization.formatter import Formatter
from commera.orders.packages import (
	get_delivered_at,
	get_undated_shipments,
	is_number_early,
	read_package_shipments,
	resolve_package_hold,
	resolve_package_status,
	resolve_package_tracking,
)
from commera.orders.payments import is_credited_whole, read_taken_off
from commera.shipping.tracking import read_delivered_scans
from commera.shop import STAMP_FIELD
from commera.shop_themes.pickup_view import write_note_headline
from commera.utils import get_item_images

INVOICE_PAGE_SIZE = 20
DELIVERY_PAGE_SIZE = 10
MAX_THUMBNAILS = 6


def get_page(total: int, page: int, page_size: int) -> tuple[int, int]:
	page_count = max((total + page_size - 1) // page_size, 1)
	return min(max(cint(page), 1), page_count), page_count


def get_order_papers(order: str) -> list[dict]:
	"""The PDFs of one order for this account: its invoices, then its delivery notes. Two of a kind say their number."""
	papers = []
	for doctype, label in ((INVOICE, _("Invoice")), (DELIVERY, _("Delivery note", context="Shop order"))):
		rows = frappe.get_all(
			f"{doctype} Item",
			{ORDER_FIELDS[doctype]: order, "parenttype": doctype, "docstatus": 1, "qty": [">", 0]},
			pluck="parent",
			order_by="creation asc",
		)
		names = [name for name in dict.fromkeys(rows) if account_papers.may_read_paper(doctype, name)]
		papers += [
			{"label": f"{label} {name}" if len(names) > 1 else label, "url": get_pdf_url(doctype, name)}
			for name in names
		]
	return papers


def get_order_url(order: str) -> str:
	from urllib.parse import urlencode

	return url("/account/orders/detail") + "?" + urlencode({"order_id": order})


# -- invoices --------------------------------------------------------------------------------------------


def build_invoice_list_view(page: int = 1, page_size: int = INVOICE_PAGE_SIZE) -> dict:
	invoice = DocType(INVOICE)
	condition = account_papers.get_paper_condition(INVOICE, frappe.session.user)
	total = frappe.qb.from_(invoice).select(Count("*")).where(condition).run()[0][0]
	page, page_count = get_page(total, page, page_size)
	rows = (
		frappe.qb.from_(invoice)
		.select(*[invoice[field] for field in get_invoice_fields()])
		.where(condition)
		.orderby(invoice.posting_date, order=Order.desc)
		.orderby(invoice.creation, order=Order.desc)
		.limit(page_size)
		.offset((page - 1) * page_size)
		.run(as_dict=True)
	)
	subjects = read_subjects(rows)
	notes = [row.name for row in rows if row.is_return]
	refunded, kept = read_refunded_notes(notes), read_kept_credit(notes)
	pay_urls = get_pay_urls(rows)
	credited = get_credited([row.name for row in rows])
	overdue = get_overdue(rows)
	taken_off = read_taken_off([row.name for row in rows if not row.is_return], own=True)
	undone = {row.name for row in rows if is_credited_whole(row, taken_off.get(row.name, 0))}
	invoices = [
		describe_invoice(
			row,
			subjects.get(row.name),
			get_invoice_state(row, row.name in refunded | undone, row.name in kept, row.name in overdue),
			pay_urls.get(row.name),
		)
		| {"is_credited": row.name in credited}
		for row in rows
	]
	return {
		"invoices": invoices,
		"to_pay": get_money_to_pay(condition, {row["name"] for row in invoices}),
		"total": total,
		"page": page,
		"page_count": page_count,
	}


INVOICE_FIELDS = (
	"name",
	"docstatus",
	"customer",
	"company",
	"posting_date",
	"due_date",
	"is_return",
	"return_against",
	"currency",
	"conversion_rate",
	"party_account_currency",
	"grand_total",
	"rounded_total",
	"outstanding_amount",
)


def get_invoice_fields() -> list[str]:
	"""With the shop the invoice was sold in, where the site has several: a payment method can be of one only."""
	stamped = frappe.get_meta(INVOICE).has_field(STAMP_FIELD)
	return [*INVOICE_FIELDS, *([STAMP_FIELD] if stamped else [])]


def describe_invoice(row, subject: dict | None, state: dict, pay_url: str | None = None) -> dict:
	formatter = Formatter.current()
	due = get_amount_due(row)
	is_due = not cint(row.is_return) and due > CENT
	is_overdue = state["key"] == "overdue"
	amount = flt(row.rounded_total) or flt(row.grand_total)
	return {
		"name": row.name,
		"date": formatter.date(row.posting_date),
		"short_date": say_day(row.posting_date),
		"subject": subject,
		"state": state,
		"is_credit_note": bool(cint(row.is_return)),
		"is_due": is_due,
		"is_overdue": is_overdue,
		# A day gone by is said of a late invoice alone.
		"due_by": say_day(row.due_date)
		if is_due and row.due_date and (is_overdue or not is_past(row.due_date))
		else "",
		"amount": abs(amount),
		# A part already paid: the total alone would ask for it twice.
		"amount_due": due if is_due and due < abs(amount) - CENT else None,
		"currency": row.currency,
		"pdf_url": get_pdf_url(INVOICE, row.name),
		# None where the shop has no online method for it.
		"pay_url": pay_url,
	}


def say_day(value, *, long: bool = False) -> str:
	"""`5 nov.`, or `5 novembre`, with its year where it is another one."""
	formatter = Formatter.current()
	if getdate(value).year == getdate().year:
		return formatter.day(value, long=long)
	return formatter.date(value, "long" if long else "medium")


def get_invoice_state(row, is_undone: bool, is_kept: bool, is_overdue: bool) -> dict:
	"""`is_undone`: a credit note paid back, or an invoice nobody paid because credit notes took it all off."""
	due = get_amount_due(row)
	if cint(row.is_return):
		if is_undone:
			return {"key": "refunded", "label": _("Refunded", context="Invoice")}
		if due < -CENT and is_kept:
			return {"key": "kept", "label": _("Kept as credit", context="Invoice")}
		if due < -CENT:
			return {"key": "refund_due", "label": _("To be refunded", context="Invoice")}
		return {"key": "deducted", "label": _("Deducted", context="Invoice")}
	if is_overdue:
		return {"key": "overdue", "label": _("Overdue", context="Invoice")}
	if due > CENT:
		return {"key": "to_pay", "label": _("To pay", context="Invoice")}
	if is_undone:
		return {"key": "credited", "label": _("Credited", context="Invoice")}
	return {"key": "paid", "label": _("Paid", context="Invoice")}


def read_subjects(rows: list) -> dict[str, dict]:
	"""What each invoice is for: the order it bills, and for a credit note the invoice it corrects."""
	names = [row.name for row in rows]
	if not names:
		return {}
	orders = {}
	for line in frappe.get_all(
		f"{INVOICE} Item",
		{"parent": ["in", names], "parenttype": INVOICE, "sales_order": ["is", "set"]},
		["parent", "sales_order"],
		order_by="idx asc",
	):
		found = orders.setdefault(line.parent, [])
		if line.sales_order not in found:
			found.append(line.sales_order)
	readable = set(account_papers.get_visible_orders(frappe.session.user))
	subjects = {}
	for row in rows:
		if cint(row.is_return) and row.return_against:
			subjects[row.name] = {"label": _("Corrects {0}").format(row.return_against), "url": None}
		elif orders.get(row.name):
			first, extra = orders[row.name][0], len(orders[row.name]) - 1
			subjects[row.name] = {
				"label": _("{0} and {1} more").format(first, extra) if extra else first,
				"url": get_order_url(first) if first in readable else None,
			}
	return subjects


def get_money_to_pay(condition, on_this_page: set) -> dict | None:
	"""The invoices still to pay, whatever the page: how many, how much and by when. None when nothing is owed."""
	invoice = DocType(INVOICE)
	rows = (
		frappe.qb.from_(invoice)
		.select(*[invoice[field] for field in get_invoice_fields()])
		.where(condition & (invoice.is_return == 0) & (invoice.outstanding_amount > CENT))
		.orderby(invoice.due_date)
		.run(as_dict=True)
	)
	# Nothing is asked for an invoice while its credit note is to be taken off.
	credited = get_credited([row.name for row in rows])
	rows = [row for row in rows if row.name not in credited]
	if not rows:
		return None
	totals = {}
	for row in rows:
		totals[row.currency] = totals.get(row.currency, 0) + get_amount_due(row)
	count, overdue = len(rows), get_overdue(rows)
	to_come = [row for row in rows if row.due_date and not is_past(row.due_date)]
	late_since = next((row.due_date for row in rows if row.name in overdue), None)
	return {
		"count": count,
		"overdue": len(overdue),
		"label": say_how_many(count, len(overdue)),
		"totals": [{"currency": currency, "amount": flt(amount, 2)} for currency, amount in totals.items()],
		"late_since": say_day(late_since, long=True) if late_since else "",
		"due_by": say_day(to_come[0].due_date, long=True) if to_come and not late_since else "",
		"is_elsewhere": any(row.name not in on_this_page for row in rows),
		# One invoice per payment: with several, each row has its own button.
		"pay_url": get_pay_urls(rows).get(rows[0].name) if count == 1 else None,
	}


def say_how_many(count: int, overdue: int) -> str:
	if overdue == count:
		return _("1 overdue invoice") if count == 1 else _("{0} overdue invoices").format(count)
	if overdue:
		return _("{0} invoices to pay, {1} overdue").format(count, overdue)
	return _("1 invoice to pay") if count == 1 else _("{0} invoices to pay").format(count)


def get_overdue_notice() -> dict | None:
	"""For the account's home: what is owed, said there only once an invoice is late."""
	if frappe.session.user == "Guest":
		return None
	money = get_money_to_pay(account_papers.get_paper_condition(INVOICE, frappe.session.user), set())
	return money if money and money["overdue"] else None


# -- deliveries ------------------------------------------------------------------------------------------


def get_parcel_steps(state: str, is_pickup: bool = False) -> list[dict]:
	"""The four steps of a parcel; the one it is at is current. An order collected in store travels nowhere."""
	if is_pickup:
		return []
	reached = {"preparing": 0, "on_hold": 0, "shipped": 1, "out_for_delivery": 2, "delivered": 3}[state]
	labels = (
		_("Prepared", context="Parcel"),
		_("Shipped", context="Parcel"),
		_("Out for delivery", context="Parcel"),
		_("Delivered", context="Parcel"),
	)
	return [
		{"label": label, "done": index <= reached, "current": index == reached}
		for index, label in enumerate(labels)
	]


def get_parcel_state(status: str, shipment, is_held: bool) -> str:
	if status == "delivered":
		return "delivered"
	if is_held:
		return "on_hold"
	if status == "in_progress":
		return "preparing"
	if shipment and cstr(shipment.custom_shipment_status) == "Out For Delivery":
		return "out_for_delivery"
	return "shipped"


def get_parcel_headline(state: str, delivered_at, is_pickup: bool = False) -> str:
	if is_pickup:
		return write_note_headline(state, delivered_at)
	if state != "delivered":
		return {
			"preparing": _("Being prepared"),
			"on_hold": _("On hold"),
			"shipped": _("On its way"),
			"out_for_delivery": _("Arrives today"),
		}[state]
	if not delivered_at:
		return _("Delivered", context="Parcel")
	formatter, day = Formatter.current(), getdate(delivered_at)
	this_year = day.year == getdate().year
	return _("Delivered on {0}").format(formatter.day(day, long=True) if this_year else formatter.date(day))


NOTE_FIELDS = (
	"name",
	"docstatus",
	"creation",
	"customer",
	"posting_date",
	"posting_time",
	"modified",
	"custom_fulfilment_status",
	"custom_fulfilment_on_hold",
	"custom_hold_reason",
	"custom_hold_note",
	"custom_held_at",
	"custom_delivered_at",
	"custom_tracking_carrier",
	"custom_tracking_number",
	"custom_tracking_url",
)


def read_notes(user: str) -> tuple[list, dict[str, list], dict[str, list[str]]]:
	"""(notes, lines by note, notes of each order), newest first. A draft is shown for an order the account sees:
	its parcel is being prepared. An office delivery without an order shows once it is submitted."""
	orders = account_papers.get_visible_orders(user)
	customers = account_papers.get_portal_customers(user, DELIVERY)
	lines, by_order = {}, {}
	own = set()
	if orders:
		rows = frappe.get_all(
			f"{DELIVERY} Item",
			{"against_sales_order": ["in", orders], "parenttype": DELIVERY, "docstatus": ["<", 2]},
			pluck="parent",
		)
		own = set(rows)
	filters = {"is_return": 0, "docstatus": ["<", 2]}
	notes = frappe.get_all(DELIVERY, {**filters, "name": ["in", list(own)]}, NOTE_FIELDS) if own else []
	if customers:
		notes += frappe.get_all(
			DELIVERY,
			{
				"is_return": 0,
				"docstatus": 1,
				"customer": ["in", customers],
				"name": ["not in", list(own) or [""]],
			},
			NOTE_FIELDS,
			order_by="creation desc",
			limit=MAX_SCAN,
		)
	if not notes:
		return [], {}, {}
	names = [note.name for note in notes]
	for row in frappe.get_all(
		f"{DELIVERY} Item",
		{"parent": ["in", names], "parenttype": DELIVERY},
		["parent", "item_code", "item_name", "qty", "against_sales_order"],
		order_by="idx asc",
	):
		lines.setdefault(row.parent, []).append(row)
	visible = set(orders)
	readable = []
	for note in sorted(notes, key=lambda note: note.creation):
		note_orders = {
			cstr(row.against_sales_order) for row in lines.get(note.name, []) if row.against_sales_order
		}
		# A parcel that also carries the order of somebody else is not this account's to read.
		if note.customer not in customers and note_orders - visible:
			continue
		readable.append(note)
		for order in note_orders:
			by_order.setdefault(order, []).append(note.name)
	return readable[::-1], lines, by_order


def build_delivery_list_view(page: int = 1, page_size: int = DELIVERY_PAGE_SIZE) -> dict:
	notes, lines, by_order = read_notes(frappe.session.user)
	names = [note.name for note in notes]
	shipments = read_package_shipments(names)
	scans = read_delivered_scans(get_undated_shipments(notes, shipments)) if notes else {}
	statuses, pickups = read_order_statuses(list(by_order))
	states, early = {}, set()
	for note in notes:
		shipment = shipments.get(note.name)
		order = next((order for order, parcels in by_order.items() if note.name in parcels), None)
		status = resolve_package_status(note, shipment, statuses.get(order))
		if order in pickups and status == "fulfilled":
			status = "delivered"
		states[note.name] = get_parcel_state(status, shipment, bool(resolve_package_hold(note, shipment)))
		if shipment and is_number_early(status, shipment.custom_label_details):
			early.add(note.name)
	# What is still to come leads; within each half the newest is first.
	notes = sorted(notes, key=lambda note: states[note.name] == "delivered")
	page, page_count = get_page(len(notes), page, page_size)
	shown = notes[(page - 1) * page_size : page * page_size]
	images = get_item_images(list({row.item_code for note in shown for row in lines.get(note.name, [])}))
	complete = read_complete_orders(list(by_order))
	return {
		"deliveries": [
			describe_parcel(
				note,
				states[note.name],
				lines.get(note.name, []),
				images,
				None if note.name in early else resolve_package_tracking(note, shipments.get(note.name)),
				get_delivered_at(note, shipments.get(note.name), scans),
				by_order,
				complete,
				pickups,
			)
			for note in shown
		],
		"total": len(notes),
		"page": page,
		"page_count": page_count,
	}


def read_order_statuses(orders: list[str]) -> tuple[dict[str, str], set[str]]:
	"""What the store says of each order, and those collected in store."""
	if not orders:
		return {}, set()
	rows = frappe.get_all(
		"Sales Order",
		{"name": ["in", orders]},
		["name", "custom_ecommerce_status", "custom_is_store_pickup"],
	)
	return (
		{cstr(row.name): row.custom_ecommerce_status for row in rows},
		{cstr(row.name) for row in rows if cint(row.custom_is_store_pickup)},
	)


def read_complete_orders(orders: list[str]) -> set[str]:
	"""The orders whose every unit is in a parcel: only then is « parcel 1 of 2 » a promise that holds."""
	if not orders:
		return set()
	ordered, packed = {}, {}
	for row in frappe.get_all(
		"Sales Order Item", {"parent": ["in", orders], "parenttype": "Sales Order"}, ["parent", "qty"]
	):
		ordered[row.parent] = ordered.get(row.parent, 0) + flt(row.qty)
	for row in frappe.get_all(
		f"{DELIVERY} Item",
		{
			"against_sales_order": ["in", orders],
			"parenttype": DELIVERY,
			"docstatus": ["<", 2],
			"qty": [">", 0],
		},
		["against_sales_order", "qty"],
	):
		packed[row.against_sales_order] = packed.get(row.against_sales_order, 0) + flt(row.qty)
	return {order for order, qty in ordered.items() if packed.get(order, 0) >= qty}


def describe_parcel(note, state, lines, images, tracking, delivered_at, by_order, complete, pickups) -> dict:
	orders = [order for order, parcels in by_order.items() if note.name in parcels]
	order = orders[0] if orders else None
	is_pickup = order in pickups
	details = [order] if order else []
	parcels = by_order.get(order, [])
	if len(parcels) > 1:
		number = parcels.index(note.name) + 1
		details.append(
			_("Parcel {0} of {1}").format(number, len(parcels))
			if order in complete
			else _("Parcel {0}").format(number)
		)
	if tracking and tracking.get("number") and state != "delivered":
		details.append(_("No. {0}").format(tracking["number"]))
	if state == "delivered" and not delivered_at and not order:
		details.append(Formatter.current().date(note.posting_date))
	return {
		"name": note.name,
		"state": state,
		"headline": get_parcel_headline(state, delivered_at, is_pickup),
		"details": details,
		"steps": get_parcel_steps(state, is_pickup),
		"items": [
			{"title": row.item_name or row.item_code, "image": images.get(row.item_code)}
			for row in lines[:MAX_THUMBNAILS]
		],
		"more_items": max(len(lines) - MAX_THUMBNAILS, 0),
		"track_url": tracking.get("url") if tracking and state in ("shipped", "out_for_delivery") else None,
		"order_url": get_order_url(order) if order else None,
		"pdf_url": get_pdf_url(DELIVERY, note.name) if cint(note.docstatus) == 1 else None,
	}
