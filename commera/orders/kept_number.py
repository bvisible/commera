# //// Neoffice — added file (no upstream equivalent)
"""A deleted order of the shop keeps its number. Frappe takes the counter back when the last one is deleted, and the next order
read what the shop holds by the number alone: the note of a gift card, the text of a refund, a return request, an event."""

import frappe
from frappe.model.naming import _set_amended_name

from commera.sdk import STORE_ORDER_TYPE


def put_the_series_aside(doc, method=None):
	"""on_trash: delete_doc looks for the series on the document just after. It finds none, and leaves the counter alone."""
	if doc.order_type == STORE_ORDER_TYPE:
		doc.flags.kept_series, doc.naming_series = doc.naming_series, None


def give_the_series_back(doc, method=None):
	"""after_delete: what Frappe puts in the bin is the whole order. Without its series, it could not be restored."""
	if series := doc.flags.pop("kept_series", None):
		doc.naming_series = series


def leave_the_deleted_amendments_theirs(doc, method=None):
	"""before_insert: Frappe counts an amendment from the order it amends, not from a series. The « -1 » deleted, the next amendment was
	« -1 » again: its gift card, already noted under that number, was not debited."""
	if doc.order_type != STORE_ORDER_TYPE or not doc.amended_from:
		return
	name = _set_amended_name(frappe._dict(doctype=doc.doctype, amended_from=doc.amended_from))
	if not name or not is_in_the_bin(name):
		return  # numbered by its series, or never given before
	doc.set_new_name()  # its lines too, once: the insert that follows keeps what is set here
	first, _hyphen, count = name.rpartition("-")
	count = int(count)
	# One that stands is left to be refused by Frappe: the order is amended already.
	while is_in_the_bin(name) and not frappe.db.exists(doc.doctype, name):
		count += 1
		name = f"{first}-{count}"
	doc.name = name


def is_in_the_bin(name: str) -> bool:
	filters = {"deleted_doctype": "Sales Order", "deleted_name": name}
	return bool(frappe.db.exists("Deleted Document", filters))
