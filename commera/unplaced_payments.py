# //// Neoffice — added file (no upstream equivalent). Money a gateway took that never became an order.
"""A paid request with no order stays Paid, is flagged, keeps its cart and is told to the shop."""

from copy import copy

import frappe
import redis
import requests
from frappe import _
from frappe.utils import add_to_date, escape_html, get_url_to_form, now_datetime
from rq.timeouts import JobTimeoutException

from commera.account_papers import INVOICE
from commera.shop_notices import in_team_language, tell

REQUEST_DOCTYPE = "Gateway Payment Request"
FLAG = "custom_unplaced_reason"
SETTINGS = "Commera Settings"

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
	frappe.QueueOverloaded,
)
# Days a payment without an order is looked after, and minutes its buyer may still be on the page that orders it.
DAYS_LOOKED_AFTER, BUYER_STAYS = 7, 10
LOOKED_AFTER = ("Quotation", INVOICE)
# What Frappe and the storefront cache keep, beside the queue of callbacks, for what runs after the commit. And what the
# order undone would have told: an app that caught a refusal of its own leaves its words there, for the buyer to read.
LOCAL_STATE = (
	"message_log",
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
			setattr(frappe.local, name, copy(state[name]))  # it may be asked for twice
		elif hasattr(frappe.local, name):
			delattr(frappe.local, name)


def undo_to(savepoint: str) -> None:
	"""A deadlock has already undone everything, savepoint included, and a payment the payments app settles is committed: what
	is left to undo since goes whole."""
	try:
		frappe.db.rollback(save_point=savepoint)
	except frappe.db.OperationalError:
		frappe.db.rollback()


class NoPlaceLeft(frappe.QueryDeadlockError):
	"""Not one more job can be queued, even in the places kept for money (side_jobs.py). Whoever takes a payment already plays
	a deadlock again: the job of a webhook, the page of the buyer, the hourly run."""


def read_it_again(error: Exception, queued: tuple[list, dict]) -> None:
	"""The end of a payment stopped by one of RETRIED_ERRORS: nothing of it leaves."""
	forget_queued_since(queued)
	if isinstance(error, frappe.QueueOverloaded):
		raise NoPlaceLeft(str(error)) from error
	raise error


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
	"""Why this cart's card or points can no longer pay what it priced: another cart spent them since. Each is read under
	a lock kept until the order is placed, so a second payment waits for the first. A code used up since is upstream's
	to settle: the order is placed, keeps its discount and says so to the staff (discounts/usage.note_exceeded_limits)."""
	from commera.commera_loyalty.orders import get_card_shortfall
	from commera.commera_loyalty.points_orders import get_points_shortfall

	return get_card_shortfall(quotation) or get_points_shortfall(quotation)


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
def tell_the_shop(request_name: str, reason: str, subject: str | None = None, at_once: bool = False):
	doctype, name = get_paid_document(request_name)
	if not subject and doctype == INVOICE:
		subject = _("Payment to book by hand: {0}").format(name)
	tell(
		doctype,
		name,
		subject or _("Payment received without an order: {0}").format(request_name),
		describe(request_name, reason),
		about=(REQUEST_DOCTYPE, request_name),
		at_once=at_once,
	)


def describe(request_name: str, reason: str | None) -> str:
	link = get_url_to_form(REQUEST_DOCTYPE, request_name)
	return f'<p>{escape_html(reason or "")}</p><p><a href="{link}">{_("Open the payment request")}</a></p>'


def get_paid_document(request_name: str) -> tuple[str, str]:
	"""The cart, order or invoice the money came for: the merchant opens it, and may not open the payment request."""
	paid = frappe.db.get_value(REQUEST_DOCTYPE, request_name, ["ref_doctype", "ref_docname"], as_dict=True)
	if paid and paid.ref_docname and frappe.db.exists(paid.ref_doctype, paid.ref_docname):
		return paid.ref_doctype, paid.ref_docname
	return REQUEST_DOCTYPE, request_name


def look_after_all() -> None:
	"""Hourly. Money taken, no order, nobody told: whatever stopped it, the order is placed, or the shop hears why it cannot be.
	A payment the shop was told to settle is never ordered here, it may have been by hand; but the shop must have heard."""
	now = now_datetime()
	window = [add_to_date(now, days=-DAYS_LOOKED_AFTER), add_to_date(now, minutes=-BUYER_STAYS)]
	for request in read_without_an_order(creation=("between", window)):
		queued = queued_for_commit()
		frappe.db.savepoint("commera_look_after")
		try:
			look_after(request.name)
		except Exception:
			undo_to("commera_look_after")
			forget_queued_since(queued)
			frappe.log_error(
				title="A payment without an order could not be looked after",
				reference_doctype=REQUEST_DOCTYPE,
				reference_name=request.name,
			)
		# nosemgrep: frappe-manual-commit  # each payment is settled by itself
		frappe.db.commit()


def read_without_an_order(**filters) -> list[dict]:
	"""Paid, and still on its cart or its quote: no order has this money, and the shop has not booked it by hand. The money of
	an invoice paid from the account that no receipt books, too."""
	filters |= {
		"status": "Paid",
		"ref_doctype": ("in", LOOKED_AFTER),
		"capture_payment_entry": ("is", "not set"),
	}
	found = frappe.get_all(REQUEST_DOCTYPE, filters, ["name", "order_ref", FLAG], order_by="creation asc")
	return [request for request in found if not is_booked(request)]


def look_after(name: str) -> None:
	from commera.doc_events.payment_request import on_payment_request_update

	# Its webhook may be placing the order now: what it saved is read once it is done.
	request = frappe.get_doc(REQUEST_DOCTYPE, name, for_update=True)
	if request.status != "Paid" or request.ref_doctype not in LOOKED_AFTER or request.capture_payment_entry:
		return
	if not request.get(FLAG):
		on_payment_request_update(request)
	elif not was_told(name):
		# The first word may wait in a slow queue: another there would leave the next run as ignorant.
		tell_the_shop(name, request.get(FLAG), at_once=True)


def was_told(name: str) -> bool:
	"""By the bell or by e-mail."""
	doctype, document = get_paid_document(name)
	bell = {"document_type": doctype, "document_name": document, "email_content": ("like", f"%{name}%")}
	mail = {"reference_doctype": REQUEST_DOCTYPE, "reference_name": name}
	return bool(frappe.db.exists("Notification Log", bell) or frappe.db.exists("Email Queue", mail))


@in_team_language()
def name_all_left() -> list[str]:
	"""The way back to the former shop ends (way_back.py): nobody looks at the payments of this one any more."""
	left = read_without_an_order()
	names = [request.name for request in left]
	if names:
		subject = _("Payment received without an order: {0}").format(", ".join(names))
		words = "".join(describe(request.name, request.get(FLAG)) for request in left)
		tell(SETTINGS, SETTINGS, subject, words)
	return names
