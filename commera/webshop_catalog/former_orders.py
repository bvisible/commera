# //// Neoffice — added file (no upstream equivalent)
"""Orders delivered before the takeover: a note made at the desk says nothing of the delivery, so the buyer and the merchant
read « in transit » until somebody says it, order by order."""

import frappe
from frappe.query_builder.functions import Coalesce, CombineDatetime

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
