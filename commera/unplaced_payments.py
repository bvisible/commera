# //// Neoffice — added file (no upstream equivalent). Money a gateway took that never became an order.
"""A paid request with no order stays Paid, is flagged, keeps its cart and is told to the shop."""

from copy import copy

import frappe
import redis
import requests
from frappe import _
from frappe.utils import escape_html, get_url_to_form
from rq.timeouts import JobTimeoutException

from commera.shop_notices import in_team_language, tell

REQUEST_DOCTYPE = "Gateway Payment Request"
FLAG = "custom_unplaced_reason"

CUSTOM_FIELDS = {
	REQUEST_DOCTYPE: [
		{
			"fieldname": FLAG,
			"fieldtype": "Small Text",
			"label": "Order Not Placed",
			"read_only": 1,
			"no_copy": 1,
			"insert_after": "status",
		}
	]
}
PROPERTY_SETTERS = []

# Errors that pass by themselves: the payment is left to be read again, not flagged for the shop.
RETRIED_ERRORS = (
	frappe.QueryDeadlockError,
	frappe.QueryTimeoutError,
	frappe.TimestampMismatchError,
	frappe.DocumentLockedError,
	redis.exceptions.ConnectionError,
	redis.exceptions.TimeoutError,
	requests.ConnectionError,
	requests.Timeout,
	JobTimeoutException,
)
# What Frappe and the storefront cache keep, beside the queue of callbacks, for what runs after the commit.
LOCAL_STATE = (
	"_webhook_queue",
	"_realtime_log",
	"_commera_sf_hooks_registered",
	"_commera_sf_pending_bumps",
	"_commera_sf_dirty_domains",
)


def queued_for_commit() -> tuple[list, dict]:
	"""What waits for the commit, for `forget_queued_since`."""
	callbacks = [list(queue._functions) for queue in (frappe.db.before_commit, frappe.db.after_commit)]
	state = {name: copy(getattr(frappe.local, name)) for name in LOCAL_STATE if hasattr(frappe.local, name)}
	return callbacks, state


def forget_queued_since(queued: tuple[list, dict]):
	"""Frappe empties that queue on a full rollback only: back to a savepoint, the webhooks, notifications
	and jobs of an undone order would still be sent."""
	callbacks, state = queued
	for queue, functions in zip((frappe.db.before_commit, frappe.db.after_commit), callbacks, strict=True):
		queue._functions.clear()
		queue._functions.extend(functions)
	for name in LOCAL_STATE:
		if name in state:
			setattr(frappe.local, name, state[name])
		elif hasattr(frappe.local, name):
			delattr(frappe.local, name)


def is_unplaced(payment_request) -> bool:
	"""Flagged, and its cart still not an order (a second payment's cart is ordered)."""
	if not payment_request.get(FLAG) or payment_request.ref_doctype != "Quotation":
		return False
	return frappe.db.get_value("Quotation", payment_request.ref_docname, "docstatus") != 1


def is_booked(payment_request) -> bool:
	"""By us, or by the shop with the payment's reference. A receipt the shop cancelled is booked no more."""
	receipt = {"reference_no": payment_request.order_ref, "payment_type": "Receive", "docstatus": 1}
	return bool(frappe.db.exists("Payment Entry", receipt))


@in_team_language()
def report_paid_cart_without_order(payment_request, docstatus: int | None):
	"""Paid for a cart that cannot be ordered any more, unless this replays the payment that ordered it."""
	saved = frappe.db.get_value(
		REQUEST_DOCTYPE, payment_request.name, ["ref_doctype", FLAG], as_dict=True, for_update=True
	)
	if saved.ref_doctype != "Quotation" or saved.get(FLAG):
		return

	if docstatus == 1:
		reason = _(
			"The cart {0} was already ordered when this payment arrived. It has no order: check it is not a"
			" second payment, and refund it."
		)
	else:
		reason = _("The cart {0} no longer exists. This payment has no order: refund it.")
	report_unplaced_payment(payment_request, reason.format(payment_request.ref_docname))


@in_team_language()
def get_spent_elsewhere(quotation) -> str | None:
	"""Why this cart's card, points or code can no longer pay what it priced: another cart spent it since.
	Each is read under a lock kept until the order is placed, so a second payment waits for the first."""
	from commera.commera_loyalty.orders import get_card_shortfall
	from commera.commera_loyalty.points_orders import get_points_shortfall
	from commera.discounts.selection import get_discount_codes
	from commera.webshop_catalog.coupons import get_used_up_reason

	if reason := get_card_shortfall(quotation) or get_points_shortfall(quotation):
		return reason
	return next(
		filter(None, (get_used_up_reason(code, True) for code in get_discount_codes(quotation))), None
	)


def report_unplaced_payment(
	payment_request, reason: str, *, title: str = "Payment without an order", subject: str | None = None
):
	payment_request.db_set(FLAG, reason, update_modified=False)
	payment_request.add_comment("Info", reason)
	frappe.log_error(
		title=title,
		message=reason,
		reference_doctype=REQUEST_DOCTYPE,
		reference_name=payment_request.name,
	)
	try:
		tell_the_shop(payment_request.name, reason, subject)
	except Exception:
		frappe.log_error(title="Could not tell the shop about a payment without an order")


@in_team_language()
def tell_the_shop(request_name: str, reason: str, subject: str | None = None):
	link = get_url_to_form(REQUEST_DOCTYPE, request_name)
	tell(
		*get_paid_document(request_name),
		subject or _("Payment received without an order: {0}").format(request_name),
		f'<p>{escape_html(reason)}</p><p><a href="{link}">{_("Open the payment request")}</a></p>',
	)


def get_paid_document(request_name: str) -> tuple[str, str]:
	"""The cart, order or invoice the money came for: the merchant opens it, and may not open the payment request."""
	paid = frappe.db.get_value(REQUEST_DOCTYPE, request_name, ["ref_doctype", "ref_docname"], as_dict=True)
	if paid and paid.ref_docname and frappe.db.exists(paid.ref_doctype, paid.ref_docname):
		return paid.ref_doctype, paid.ref_docname
	return REQUEST_DOCTYPE, request_name
