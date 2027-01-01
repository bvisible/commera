# //// Neoffice — added file (no upstream equivalent): upstream tells of an order on the phones of its own app only.
"""An order placed online, or cancelled by its buyer, rings the bell of whoever runs the shop, and the bell rings on the
Neoffice app. No e-mail: the addresses of the shop's notices are for what waits for an answer."""

import frappe
from frappe import _
from frappe.utils import flt, get_url

from commera.localization.formatter import email_money
from commera.neo_plugin_events import is_of_a_deleted_order
from commera.platform.session import system_user_session
from commera.shop_notices import in_team_language, ring

CANCEL_NOTICE = "commera_cancel_notice"


@in_team_language()
def send(event) -> None:
	"""An `order_placed` handler. The event may come twice, the notice does not."""
	name = event.reference_name
	if not frappe.db.exists("Sales Order", name) or is_of_a_deleted_order(event.created_at, name):
		return
	order = frappe.get_doc("Sales Order", name)
	total = email_money(flt(order.rounded_total) or order.grand_total, order.currency)
	subject = _("New order {0}: {1}, {2}").format(name, order.customer_name or order.customer, total)
	ring(order.doctype, name, subject, link=get_url(f"/commera/orders/{name}"), once=True)


def tell_of_a_cancel(name: str, written_unsent: float = 0, by_staff: bool = False) -> None:
	"""Its buyer cancelled it. Money no provider gives back (a transfer, cash) waits for the shop to send it: nobody knew.
	`written_unsent`: what the cancel wrote as paid back though nobody has sent it."""
	if by_staff or frappe.has_permission("Sales Order", "create"):
		return  # the shop's own gesture
	frappe.db.savepoint(CANCEL_NOTICE)
	try:
		ring_for_a_cancel(name, written_unsent)
	except Exception:
		# A provider may have given the money back already: the cancel stands, told or not.
		frappe.db.rollback(save_point=CANCEL_NOTICE)
		frappe.log_error("Cancelled order not told", frappe.get_traceback(), "Sales Order", name)
		frappe.clear_messages()  # the buyer would read the refusal of a bell


@in_team_language()
def ring_for_a_cancel(name: str, written_unsent: float) -> None:
	order = frappe.get_doc("Sales Order", name)
	buyer = order.customer_name or order.customer
	if owed := flt(written_unsent + get_money_to_send(name), 2):
		owed = email_money(owed, order.currency)
		subject = _("{0} cancelled order {1}: {2} to give back").format(buyer, name, owed)
	else:
		subject = _("{0} cancelled order {1}").format(buyer, name)
	ring(order.doctype, name, subject, link=get_url(f"/commera/orders/{name}"), once=True)


def get_money_to_send(name: str, status: dict | None = None) -> float:
	"""All the order still holds. The status offers to refund one receipt at a time: 60 by transfer and 40 in cash read 60."""
	from commera import refunds
	from commera.commera_loyalty.orders import get_part_by_card
	from commera.orders.refunds import get_refund_status  # it imports this module

	status = status or get_refund_status(name)
	if not status["can_refund"]:
		return 0
	# What a provider is sending back is on its way: the status counts it in the money held, not in the refund it offers.
	if status["pending"]:
		held = flt(status["refundable_amount"])
	else:  # what a gift card paid by journal goes back to the card: it is no money to send
		part = get_part_by_card(frappe.get_doc("Sales Order", name))
		held = max(flt(status["remaining_captured"]) - part, 0.0)
	if not refunds.get_invoices(name):
		return held
	with system_user_session():
		owed = refunds.get_credit_to_give(
			name
		)  # on an invoice of several orders, a part of the money is another one's
	return min(held, owed / (flt(status["receipt_conversion"]) or 1))
