# //// Neoffice — added file (no upstream equivalent). Upstream marks a refund Failed on any error of the call, silence
# //// included, and the shop then gives the same money back a second time.
"""Refunds the provider never answered: they stay Pending, and hold their amount, until it is known what became of them."""

import frappe
from bwh_payments_core.connectors import GatewayUnavailableError
from bwh_payments_core.engine.refund import normalise_refund_status
from bwh_payments_core.models import RefundResult
from frappe.utils import add_to_date, flt, now_datetime

REFUND, REQUEST = "Gateway Refund", "Gateway Payment Request"
UNANSWERED = {"status": "Pending", "refund_id": ["is", "not set"]}
# Minutes a provider may take to show a refund whose answer was lost.
WAIT = 10
# A provider that waited too long, was asked twice or too often refused nothing.
UNSURE = (408, 409, 429)


def was_refused(error: BaseException | None) -> bool:
	"""The provider said no: nothing left. Silence, a line that broke or an error of its own says nothing."""
	if isinstance(error, GatewayUnavailableError):
		return False
	if isinstance(error, frappe.ValidationError):
		return getattr(error, "status_code", None) not in UNSURE  # PayPal's own errors carry one
	status = getattr(error, "http_status", None) or 0  # Stripe's own errors
	return 400 <= status < 500 and status not in UNSURE


def get_lost_refunds(payment_request: str) -> list:
	"""One without an error may still be waiting for its answer: it is lost after a while."""
	rows = frappe.get_all(
		REFUND,
		filters={"payment_request": payment_request, **UNANSWERED},
		fields=["name", "amount", "error", "creation"],
		order_by="creation asc",
	)
	return [row for row in rows if row.error or is_old(row)]


def is_old(row) -> bool:
	return row.creation < add_to_date(now_datetime(), minutes=-WAIT)


def look_up(payment_request: str, quiet: bool = False):
	"""Asks the provider what became of them. Nothing changes when it cannot say, and a person says it on the refund.
	`quiet`: nobody is told of one that never left, because somebody is refunding right now."""
	lost = get_lost_refunds(payment_request)
	if not lost:
		return
	request = frappe.get_doc(REQUEST, payment_request)
	settings = request.get_gateway_settings()
	try:
		shown = getattr(settings, "look_up_refunds", settings.list_refunds)(request.order_ref)
	except Exception:
		frappe.log_error(title="A refund could not be looked up at the provider", defer_insert=True)
		return
	if shown is None:
		return
	shown = [RefundResult.model_validate(result) for result in shown]
	known = {"payment_request": payment_request, "refund_id": ["is", "set"]}
	known = set(frappe.get_all(REFUND, known, pluck="refund_id"))
	known |= name_the_ones_said_sent(payment_request, shown, known)
	for row in lost:
		found = next((result for result in shown if is_this_one(result, row, known)), None)
		if found:
			known.add(found.refund_id)
		elif not is_old(row):
			continue
		settle(row.name, found, quiet)


def name_the_ones_said_sent(payment_request: str, shown: list, known: set) -> set:
	"""A refund a person said was sent has no id: it takes its own first, or a later one of the same amount would."""
	named = set()
	said = {"payment_request": payment_request, "status": "Processed", "refund_id": ["is", "not set"]}
	for row in frappe.get_all(REFUND, said, ["name", "amount"], order_by="creation asc"):
		left = [result for result in shown if normalise_refund_status(result.status) != "Failed"]
		if found := next((result for result in left if is_this_one(result, row, known | named)), None):
			frappe.db.set_value(REFUND, row.name, "refund_id", found.refund_id)
			named.add(found.refund_id)
	return named


def settle(name: str, found: RefundResult | None, quiet: bool):
	frappe.get_doc(REFUND, name).settle(found, quiet=quiet)  # it locks its row and reads it again


def is_this_one(result: RefundResult, row, known: set) -> bool:
	if not result.refund_id or result.refund_id in known:
		return False
	return result.amount is None or flt(result.amount, 2) == flt(row.amount, 2)


def look_up_for_order(order_id: str):
	"""Before the order's money is counted: a refund nobody answered holds it."""
	from commera.doc_events.payment_entry import read_order_gateway_requests

	for request in read_order_gateway_requests(order_id):
		look_up(request.name, quiet=True)


def look_up_all():
	"""Hourly: no order stays held by a silence nobody looks into."""
	for name in set(frappe.get_all(REFUND, UNANSWERED, pluck="payment_request")):
		try:
			look_up(name)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
		except Exception:
			frappe.db.rollback()
			frappe.log_error(title="A refund could not be looked up at the provider")
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
