# //// Neoffice — added file (no upstream equivalent)
"""An order collected in store, for the shop admin: set aside, told, handed over and paid at the counter, or taken back.

The work is in orders/neo_pickup.py and orders/till.py; here only the rights, and one answer for one click.
"""

import frappe
from frappe.utils.data import cstr, flt

from commera.orders import neo_pickup as pickup
from commera.orders import till
from commera.orders.payments import require_payment_permission
from commera.platform.request_keys import run_once_per_request_key


@frappe.whitelist()
def get_pickup_preview(sales_order: str, items: str | list | None = None, note: str | None = None):
	"""What « Ready » will do: where each line comes from, and the e-mail that leaves."""
	frappe.has_permission("Sales Order", doc=sales_order, ptype="read", throw=True)
	return pickup.preview_ready(sales_order, items, note)


@frappe.whitelist(methods=["POST"])
def mark_pickup_ready(
	sales_order: str,
	items: str | list | None = None,
	note: str | None = None,
	request_key: str | None = None,
):
	"""Set the selected (or all) goods aside at the pickup place and tell the buyer."""
	frappe.has_permission("Sales Order", doc=sales_order, ptype="read", throw=True)
	frappe.has_permission("Delivery Note", ptype="create", throw=True)
	return run_once_per_request_key(
		"mark_pickup_ready",
		request_key,
		[sales_order, frappe.parse_json(items) if items else None, cstr(note).strip()],
		lambda: pickup.mark_ready(sales_order, items, note),
	)


@frappe.whitelist(methods=["POST"])
def undo_pickup_ready(sales_order: str, delivery_note: str):
	"""No longer ready: the goods are to prepare again, and stay where they are."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="delete", throw=True)
	return pickup.undo_ready(sales_order, delivery_note)


@frappe.whitelist(methods=["POST"])
def resend_pickup_email(sales_order: str, delivery_note: str):
	"""Tell the buyer again that their order is ready."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="write", throw=True)
	return pickup.resend_ready_email(sales_order, delivery_note)


@frappe.whitelist()
def get_counter(sales_order: str, delivery_note: str | None = None):
	"""What the handover, or a payment at the counter, needs when its window opens: the amount and the open tills."""
	frappe.has_permission("Sales Order", doc=sales_order, ptype="read", throw=True)
	return pickup.read_counter(sales_order, delivery_note)


@frappe.whitelist(methods=["POST"])
def hand_over_pickup(
	sales_order: str,
	delivery_note: str,
	method: str | None = None,
	amount: float | None = None,
	expected_due: float | None = None,
	mode_of_payment: str | None = None,
	till_session: str | None = None,
	tills_shown: str | list | None = None,
	request_key: str | None = None,
):
	"""The buyer leaves with the goods. `method` (cash, card, twint) collects `amount` with them; without one, nothing is collected."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="submit", throw=True)
	payment = None
	if method:
		require_payment_permission(sales_order)
		payment = {
			**till.read_answer(method, mode_of_payment, till_session, tills_shown),
			"amount": flt(amount),
			"expected_due": None if expected_due is None else flt(expected_due),
		}
	return run_once_per_request_key(
		"hand_over_pickup",
		request_key,
		[sales_order, delivery_note, payment],
		lambda: pickup.hand_over(sales_order, delivery_note, payment),
	)


@frappe.whitelist(methods=["POST"])
def undo_pickup_handover(sales_order: str, delivery_note: str):
	"""The goods did not leave after all: back at the place, to prepare again. Money received stays received."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="cancel", throw=True)
	return pickup.undo_hand_over(sales_order, delivery_note)
