# //// Neoffice — added file (no upstream equivalent)
"""What Refund offers, in the shop and at the desk, once a part of the order came back: what its credit notes owe goes back
first, all the money only when somebody chooses it. The refund itself is orders/neo_refunds.py."""

import frappe
from frappe import _
from frappe.utils.data import flt, strip_html

from commera import refunds
from commera.commera_b2b.customizations import SALES_ORDER_FIELD
from commera.events.order_events import gateway_refund_status
from commera.orders.desk_returns import gives_back_no_more
from commera.orders.neo_refunds import is_full_refund
from commera.orders.refunds import get_refund_status
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.sdk import STORE_ORDER_TYPE

CAPTURE = ("reference_no", "mode_of_payment", "paid_from_account_currency")


def read_offer(order_id: str, status: dict) -> dict:
	"""`came_back`: what the credit notes owe, zero when they are paid: all the money left is then somebody's choice. `waits`:
	why it cannot go back, as the refund would refuse it. Neither when all the money goes back without a question.
	`version`: the balance's, with the offer, which a credit note changes and the balance does not show."""
	if not status["can_refund"]:
		return {}
	offer = count_offer(order_id, status)
	return {**offer, "version": f"{status['version']}:{offer.get('came_back', '')}"}


def require_same_offer(order_id: str, expected_version: str | None) -> str | None:
	"""A window opened before a part of the order came back still says all the money. The balance's own version."""
	version, offered, _came_back = (expected_version or "").partition(":")
	if not offered:
		return expected_version
	with latest_committed_reads():
		offer = read_offer(order_id, get_refund_status(order_id))
	if offer.get("version") != expected_version:
		frappe.throw(_("This refund has changed. Review the latest balance and try again."))
	return version


def count_offer(order_id: str, status: dict) -> dict:
	capture = frappe.db.get_value("Payment Entry", status["receipt"], CAPTURE, as_dict=True)
	if not status["manual"] and gave_back_its_one_refund(capture):
		once = _("{0} gives a payment back only once: pay the rest back by hand, from its credit note.")
		return {"came_back": 0, "waits": once.format(capture.mode_of_payment)}
	if not (invoices := refunds.get_invoices(order_id)):
		return {}
	rate = flt(status["receipt_conversion"]) or 1  # the notes count in the books' currency
	whole = flt(status["refundable_amount"]) * rate
	failed = get_failed_payouts(order_id, capture)
	owed = refunds.get_credit_to_give(order_id, full=False) + failed
	full = is_full_refund(order_id, whole, capture)
	tolerance = refunds.TOLERANCE if full else refunds.CENT
	if flt(whole - owed, 2) <= tolerance:
		return {}
	credited = len(refunds.get_order_documents(order_id)) > len(invoices)
	possible, refusal = owed, None
	if full:  # it makes the missing credit notes itself
		if not credited and are_billed_whole(order_id, invoices, whole):
			return {}
		possible, refusal = count_the_whole(order_id, failed)
	waits = flt(whole - possible, 2) > tolerance
	if not credited and not waits:
		return {}
	precision = frappe.get_precision("Sales Order", "grand_total", status["currency"])
	return {
		"came_back": count_in_the_orders_currency(owed, rate, precision),
		"waits": (refusal or refunds.say_credit_note_needed(order_id)) if waits else None,
	}


def gave_back_its_one_refund(capture) -> bool:
	"""And the books show it. Money sent back and not booked is not paid again: Refund writes it down, asking nothing."""
	if not gives_back_no_more(capture):
		return False
	filters = {"order_ref": capture.reference_no, "gateway": capture.mode_of_payment}
	request = frappe.db.get_value("Gateway Payment Request", filters, "name")
	booked = {"payment_request": request, "status": ["!=", "Failed"], "payment_entry": ["is", "set"]}
	return bool(frappe.db.exists("Gateway Refund", booked)) and not refunds.get_unbooked_refunds(request)


def are_billed_whole(order_id: str, invoices: list, whole: float) -> bool:
	"""Nothing came back and the invoices are this order's alone, for all its money: no credit note to count first."""
	if any(share < 1 for share in refunds.get_order_shares(order_id).values()):
		return False
	fields = ["currency", "party_account_currency", "base_rounded_total", "base_grand_total", "rounded_total"]
	rows = frappe.get_all("Sales Invoice", {"name": ["in", invoices]}, [*fields, "grand_total"])
	return flt(whole - sum(refunds.get_account_total(row) for row in rows), 2) <= refunds.TOLERANCE


def count_the_whole(order_id: str, failed: float) -> tuple[float, str | None]:
	"""What the credit notes would owe with those still to make, or why they cannot be made: what ERPNext then says is for
	who gives all the money back, not for who opens the order."""
	said = len(frappe.local.message_log)
	try:
		with system_user_session():
			return refunds.get_credit_to_give(order_id, settled=True) + failed, None
	except frappe.ValidationError as error:
		return 0, strip_html(str(error))
	finally:
		del frappe.local.message_log[said:]


def count_in_the_orders_currency(owed: float, rate: float, precision: int) -> float:
	amount = flt(owed / rate, precision)
	# Rounded up, the refund would ask for a cent the notes do not owe.
	if flt(amount * rate - owed, 2) > refunds.CENT:
		amount = flt(amount - 10**-precision, precision)
	return amount


def get_failed_payouts(order_id: str, capture) -> float:
	"""A provider that failed after its yes leaves the credit note paid in the books, until the next refund cancels that
	entry (orders/refunds.py, cancel_failed_refund_entries)."""
	if not capture.reference_no:
		return 0
	filters = {
		"payment_type": "Pay",
		"docstatus": 1,
		"reference_no": capture.reference_no,
		"mode_of_payment": capture.mode_of_payment,
		SALES_ORDER_FIELD: order_id,
	}
	rows = frappe.get_all("Payment Entry", filters=filters, fields=["name", "paid_amount"])
	return sum(flt(row.paid_amount) for row in rows if gateway_refund_status(row.name) == "Failed")


def name_the_order(doc, method=None):
	"""Before a credit note is validated. A line written by hand, the delivery alone, names no order and the form shows no
	field for it: the note was nobody's, and Refund asked for it again."""
	if not doc.is_return or not doc.return_against:
		return
	if any(
		row.sales_order or row.sales_invoice_item for row in doc.items
	):  # a copied line says by itself whose it is
		return
	billed = {"parent": doc.return_against, "sales_order": ["is", "set"]}
	orders = frappe.get_all("Sales Invoice Item", billed, pluck="sales_order", distinct=True)
	if len(orders) == 1 and frappe.db.get_value("Sales Order", orders[0], "order_type") == STORE_ORDER_TYPE:
		for row in doc.items:
			row.sales_order = orders[0]
