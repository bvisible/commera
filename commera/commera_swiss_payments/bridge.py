# //// Neoffice — added file (no upstream equivalent). The payments app says a Payment Intent moved (webhook, poll,
# //// TWINT's fast poll): the checkout's request reads it back and Commera places the order. Money the provider sent
# //// back by itself is told to the shop.
"""Payment Intent to Gateway Payment Request, after the intent's change is committed.

Placing the order inside the intent's own save would undo the recorded payment when the order is refused.
"""

import frappe
from bwh_payments_core.engine.payment_request import CLOSED_STATUSES
from frappe import _
from frappe.utils import escape_html, get_url_to_form
from frappe.utils.user import get_users_with_role

from commera.account_papers import INVOICE
from commera.commera_payment_gateways import lost_refunds
from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE, has_payments
from commera.core import system_user_session
from commera.roles import COMMERA_ADMIN
from commera.unplaced_payments import is_booked

MOVED_STATUSES = ("succeeded", "failed", "canceled", "refunded")


def on_payment_intent_update(intent, method=None):
	if intent.reference_doctype != REQUEST_DOCTYPE or not intent.has_value_changed("status"):
		return
	if intent.status not in MOVED_STATUSES:
		return
	job = "report_refund" if intent.status == "refunded" else "sync_request"
	frappe.enqueue(
		f"commera.commera_swiss_payments.bridge.{job}",
		queue="short",
		enqueue_after_commit=True,
		now=frappe.flags.in_test,
		intent_name=intent.name,
	)


def sync_request(intent_name: str):
	request_name = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": intent_name}, "name")
	if not request_name:
		return
	try:
		with system_user_session():
			request = frappe.get_doc(REQUEST_DOCTYPE, request_name)
			request.sync_status()
			if request.status in CLOSED_STATUSES and is_paid(intent_name):
				request.take_late_payment()
	except (frappe.QueryDeadlockError, frappe.QueryTimeoutError) as error:
		# The only error Frappe runs a job again for.
		raise frappe.RetryBackgroundJobError from error


def is_paid(intent_name: str) -> bool:
	return frappe.db.get_value("Payment Intent", intent_name, "status") == "succeeded"


def get_paid_after_closing(window) -> list[str]:
	"""The requests that closed before their money came, for the sweep: the job above may never have run."""
	if not has_payments():
		return []
	closed = {"status": ["in", CLOSED_STATUSES], "creation": window, "order_ref": ["is", "set"]}
	requests = {
		row.order_ref: row.name for row in frappe.get_all(REQUEST_DOCTYPE, closed, ["name", "order_ref"])
	}
	if not requests:
		return []
	paid = {"name": ["in", list(requests)], "status": "succeeded"}
	return [requests[intent] for intent in frappe.get_all("Payment Intent", paid, pluck="name")]


def report_refund(intent_name: str):
	"""Money sent back without the shop asking is told to it: the books still hold it as received."""
	fields = ["name", "gateway", "status", "order_ref", "ref_doctype", "ref_docname"]
	request = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": intent_name}, fields, as_dict=True)
	if not request or request.status not in ("Paid", "Partially Refunded"):
		return
	lost_refunds.look_up(request.name)  # one of ours it never answered: this is its answer
	# The shop's own refund is recorded before the provider is asked.
	asked = {"payment_request": request.name, "status": ["!=", "Failed"]}
	if frappe.db.exists("Gateway Refund", asked):
		return

	order = request.ref_docname
	if request.ref_doctype == INVOICE:
		order = None
	elif request.ref_doctype != "Sales Order":
		ordered = {"prevdoc_docname": request.ref_docname, "docstatus": 1}
		order = frappe.db.get_value("Sales Order Item", ordered, "parent")
	doctype, name = ("Sales Order", order) if order else (REQUEST_DOCTYPE, request.name)
	message = _(
		"{0} sent money back for {1}, on its own side. Nothing is booked yet: check the amount there, then use"
		" Refund on the order for exactly that amount."
	)
	if request.ref_doctype == INVOICE:
		doctype, name = INVOICE, request.ref_docname
		message = _(
			"{0} sent money back for the invoice {1}, on its own side. Nothing is booked yet: check the amount there,"
			" then enter a payment to the customer for exactly that amount."
		)
		if not is_booked(request):
			# The amount sent back is not known here (a part of it reads the same): the shop enters both.
			message = _(
				"{0} sent money back for the invoice {1}, on its own side, and its payment was never booked. Enter"
				" that payment with the reference {2}, then a payment to the customer for the amount sent back:"
				" what is left can then be paid online again."
			)
	message = message.format(request.gateway, name, request.order_ref)
	with system_user_session():
		frappe.get_doc(doctype, name).add_comment("Info", message)
	frappe.log_error(
		title="Money sent back at the provider",
		message=message,
		reference_doctype=doctype,
		reference_name=name,
	)
	try:
		send_to_the_shop(message, doctype, name)
	except Exception:
		frappe.log_error(title="Could not tell the shop about money sent back at the provider")


def send_to_the_shop(message: str, doctype: str, name: str):
	recipients = [user for user in get_users_with_role(COMMERA_ADMIN) if user != "Administrator"]
	if not recipients:
		return

	link = get_url_to_form(doctype, name)
	frappe.sendmail(
		recipients=recipients,
		subject=_("Money sent back at the provider: {0}").format(name),
		message=f'<p>{escape_html(message)}</p><p><a href="{link}">{escape_html(name)}</a></p>',
		reference_doctype=doctype,
		reference_name=name,
	)
