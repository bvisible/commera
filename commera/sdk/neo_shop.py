# //// Neoffice — added file (no upstream equivalent)
"""The newsletter asks for a confirmation, and the menus are the site's."""

import frappe
from frappe import _
from frappe.utils import now_datetime
from frappe.utils.data import cstr, sha256_hash

from commera.sdk import shop as upstream
from commera.sdk.types import Menu

NEWSLETTER_REQUESTS_PREFIX = "commera:newsletter_requests:"
MAX_NEWSLETTER_REQUESTS_PER_HOUR = 3


def read_menu(handle: str) -> Menu | None:
	if handle == "main-menu":
		return {"handle": handle, "title": _("Main menu"), "items": upstream.get_main_menu_items()}
	if handle == "footer":
		return {
			"handle": handle,
			"title": _("Footer", context="Storefront navigation"),
			"items": [upstream.get_footer_menu_item(section) for section in upstream.get_footer_sections()],
		}
	return None


def delete_expired_newsletter_confirmations() -> None:
	frappe.db.delete(upstream.NEWSLETTER_CONFIRMATION, {"expires_on": ("<", now_datetime())})


def get_newsletter_confirmation_name(code: str) -> str:
	# Hashed, so a copy of the table holds no code that still works.
	return sha256_hash(cstr(code))


def is_newsletter_member(email: str) -> bool:
	return bool(
		frappe.db.exists(
			"Email Group Member",
			{"email_group": upstream.NEWSLETTER_EMAIL_GROUP, "email": email, "unsubscribed": 0},
		)
	)


def is_newsletter_request_limit_reached(email: str) -> bool:
	"""Counts one more request for `email`, whatever the spelling: a stranger cannot fill an inbox."""
	key = frappe.cache.make_key(f"{NEWSLETTER_REQUESTS_PREFIX}{email.lower()}")
	requests = frappe.cache.incrby(key, 1)
	if requests == 1:
		frappe.cache.expire(key, 60 * 60)
	return requests > MAX_NEWSLETTER_REQUESTS_PER_HOUR


# See subscribe_to_newsletter.
def add_newsletter_member(email: str):
	if not frappe.db.exists("Email Group", upstream.NEWSLETTER_EMAIL_GROUP):
		frappe.get_doc({"doctype": "Email Group", "title": upstream.NEWSLETTER_EMAIL_GROUP}).insert(
			ignore_permissions=True
		)
	member = frappe.db.get_value(
		"Email Group Member", {"email_group": upstream.NEWSLETTER_EMAIL_GROUP, "email": email}
	)
	if member:
		frappe.db.set_value("Email Group Member", member, "unsubscribed", 0)
		return
	frappe.get_doc(
		{"doctype": "Email Group Member", "email_group": upstream.NEWSLETTER_EMAIL_GROUP, "email": email}
	).insert(ignore_permissions=True)
