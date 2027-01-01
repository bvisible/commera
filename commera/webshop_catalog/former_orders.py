# //// Neoffice — added file (no upstream equivalent)
"""Orders taken before the takeover. Delivered: a note made at the desk says nothing of the delivery, so the buyer and the
merchant read « in transit » until somebody says it, order by order. And paid in a way nobody chose."""

import frappe
from frappe.query_builder import Interval
from frappe.query_builder.functions import Coalesce, CombineDatetime

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.prices import MARKET_FIELD
from commera.commera_b2b.customizations import VIA_API_FIELD

SAYS, SINCE = "custom_fulfilment_status", "custom_delivered_at"


def tell_the_delivered(kept: dict) -> int:
	"""Once, at the first takeover: « Delivered » on each note of an order that is, at the day of the note as its page says
	(packages.read_order_packages), unless a carrier has the parcel. An order sent since is told by who sends it."""
	if "notes" in kept:
		return 0
	line, note = frappe.qb.DocType("Delivery Note Item"), get_notes()
	order, link = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Shipment Delivery Note")
	found = (
		frappe.qb.from_(line)
		.join(note)
		.on(note.name == line.parent)
		.join(order)
		.on(order.name == line.against_sales_order)
		.left_join(link)
		.on((link.delivery_note == note.name) & (link.docstatus < 2))
		.select(note.name)
		.distinct()
		.where((order.docstatus == 1) & (order.custom_ecommerce_status == "Delivered"))
		.where((note.docstatus == 1) & (note.is_return == 0) & (Coalesce(note[SAYS], "") == ""))
		.where(link.name.isnull())
	)
	kept["notes"] = sorted(found.run(pluck=True))
	return write(kept["notes"], "", "Delivered", CombineDatetime(note.posting_date, note.posting_time))


def forget_the_delivered(kept: dict) -> int:
	return write(kept.pop("notes", []), "Delivered", None, None)


def get_notes():
	return frappe.qb.DocType("Delivery Note")


def write(names: list, said: str, word: str | None, since) -> int:
	"""`word` on the notes that still say `said`: what somebody wrote in between stays."""
	note = get_notes()
	if names:
		changed = frappe.qb.update(note).set(note[SAYS], word).set(note[SINCE], since)
		changed.where(note.name.isin(names) & (Coalesce(note[SAYS], "") == said)).run()
	return len(names)


def find_with_an_invented_mode() -> list[str]:
	"""The orders the former shop took while each new one was given cash on delivery (neo_order_access). One of this shop names
	the market its cart was priced in, amended too, and carries the key of its link from its first minute, where one of the
	former shop gets it with an email; or it comes from a quote or from the partner API."""
	order, line = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Sales Order Item")
	cart = frappe.qb.DocType("Quotation")
	keyed_late = order.custom_order_access_key_issued_on > order.creation + Interval(minutes=1)
	found = (
		frappe.qb.from_(order)
		.left_join(line)
		.on(line.parent == order.name)
		.left_join(cart)
		.on(cart.name == line.prevdoc_docname)
		.select(order.name)
		.distinct()
		.where(
			(order.order_type == "Shopping Cart") & (order.custom_ecommerce_payment_mode == COD_PAYMENT_MODE)
		)
		.where((Coalesce(order.custom_order_access_key, "") == "") | keyed_late)
		.where((Coalesce(order[VIA_API_FIELD], 0) == 0) & (Coalesce(order[MARKET_FIELD], "") == ""))
		# Asked of the cart: Frappe 16 writes the name of any cart in the order's own link to a quote.
		.where(Coalesce(cart.commera_is_b2b_quote, 0) == 0)
	)
	return found.run(pluck=True)
