# //// Neoffice — added file (no upstream equivalent). The payments app says a Payment Intent moved (webhook, poll,
# //// TWINT's fast poll): the checkout's request reads it back and Commera places the order.
"""Payment Intent to Gateway Payment Request, after the intent's change is committed.

Placing the order inside the intent's own save would undo the recorded payment when the order is refused.
"""

import frappe

from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE
from commera.core import system_user_session

MOVED_STATUSES = ("succeeded", "failed", "canceled")


def on_payment_intent_update(intent, method=None):
	if intent.reference_doctype != REQUEST_DOCTYPE or not intent.has_value_changed("status"):
		return
	if intent.status not in MOVED_STATUSES:
		return
	frappe.enqueue(
		"commera.commera_swiss_payments.bridge.sync_request",
		queue="short",
		enqueue_after_commit=True,
		now=frappe.flags.in_test,
		intent_name=intent.name,
	)


def sync_request(intent_name: str):
	request_name = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": intent_name}, "name")
	if not request_name:
		return
	with system_user_session():
		frappe.get_doc(REQUEST_DOCTYPE, request_name).sync_status()
