import frappe
from frappe import _

# //// Neoffice — upstream's two imports for the notice left with it: commera/shop_notices.py writes it.
from frappe.utils import escape_html, get_link_to_form
from frappe.utils.user import get_users_with_role

from commera.localization.formatter import email_money
from commera.platform.roles import COMMERA_ADMIN
from commera.shop_notices import in_team_language, tell  # //// Neoffice — see _send_owner_alert

STORE_OWNER_ROLES = (COMMERA_ADMIN, "System Manager")
OWNER_ALERT_CLAIM_SECONDS = 7 * 86400


def notify_store_owners(doc, method=None, payment_request=None):
	"""`on_late_payment` hook: alert store owners by email and Desk without changing the cart or order."""
	alert_store_owners(doc, payment_request, kind="late_payment")


def alert_store_owners(doc, payment_request, *, kind: str = "late_payment", reason: str | None = None):
	"""Deliver a deduplicated Desk and email alert to store owners without risking outer rollbacks."""
	try:
		_send_owner_alert(doc, payment_request, kind=kind, reason=reason)
	except Exception:
		title = (
			"Could not notify the store owners of a gift card shortfall"
			if kind == "gift_card_shortfall"
			else "Could not notify the store owners of a late payment"
		)
		frappe.log_error(
			title=title,
			reference_doctype=doc.doctype,
			reference_name=doc.name,
			defer_insert=True,
		)


# //// Neoffice — for the bell alone (shop_notices.get_people): never the recipients of an e-mail.
def get_store_owners() -> list[str]:
	return sorted({user for role in STORE_OWNER_ROLES for user in get_users_with_role(role)} - {"Guest"})


@in_team_language()  # //// Neoffice — upstream: the language of the buyer who pays, or English in a job
def _send_owner_alert(doc, payment_request, *, kind: str, reason: str | None) -> None:
	# //// Neoffice — upstream e-mails every holder of the two roles, in one message: a dozen accounts here, some outside the
	# //// business. `tell` writes to the addresses the shop chose, even when nobody holds the roles, and rings who runs it.
	subject, message = _build_owner_alert_content(doc, payment_request, kind=kind, reason=reason)
	if _has_owner_alert(doc, subject) or not _claim_owner_alert(payment_request, kind):
		return
	tell(doc.doctype, doc.name, subject, message)  # //// Neoffice — see above


def _build_owner_alert_content(doc, payment_request, *, kind: str, reason: str | None) -> tuple[str, str]:
	amount = email_money(payment_request.amount, payment_request.currency_code)
	if kind == "gift_card_shortfall":
		subject = _("Gift card shortfall after {0} payment: {1} ({2})").format(
			payment_request.gateway, doc.name, payment_request.name
		)
		lines = (
			_(
				"A split-tender {0} payment of {1} settled, but the applied gift card could not be debited."
			).format(payment_request.gateway, amount),
			_("Reason: {0}").format(escape_html(reason or "")),
			_("Document: {0}").format(get_link_to_form(doc.doctype, doc.name)),
			_(
				"No order was placed and no gift card balance was taken below zero. Review and refund the gateway payment."
			),
		)
		return subject, "".join(f"<p>{line}</p>" for line in lines)

	subject = _("{0} payment received after the checkout closed: {1} ({2})").format(
		payment_request.gateway, doc.name, payment_request.name
	)
	receipt = escape_html(payment_request.gateway_transaction_ref) or _("Not sent")
	lines = (
		_("A {0} payment of {1} arrived after the checkout closed.").format(payment_request.gateway, amount),
		_("Document: {0}").format(get_link_to_form(doc.doctype, doc.name)),
		_("Receipt: {0}").format(receipt),
		_("Commera did not change the cart or the order. Find the payment in your {0} account.").format(
			payment_request.gateway
		),
		_("Then refund the payment, or make the order yourself."),
	)
	return subject, "".join(f"<p>{line}</p>" for line in lines)


def _has_owner_alert(doc, subject: str) -> bool:
	return bool(
		frappe.db.exists(
			"Notification Log",
			{"document_type": doc.doctype, "document_name": doc.name, "subject": subject},
		)
	)


def _claim_owner_alert(payment_request, kind: str) -> bool:
	key = frappe.cache.make_key(f"commera:owner_alert:{kind}:{payment_request.name}")
	# make_key above scopes the key to the site; plain set is needed for an atomic NX claim.
	if not frappe.cache.set(key, 1, nx=True, ex=OWNER_ALERT_CLAIM_SECONDS):  # nosemgrep
		return False
	frappe.db.after_rollback.add(lambda: frappe.cache.delete(key))
	return True
