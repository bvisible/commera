# //// Neoffice — added file (no upstream equivalent): upstream writes to everyone who holds a role.
"""What the shop must hear of. By e-mail at the addresses it chose, else at the contact form's: a role never decides of one
(tests/test_no_email_by_role.py). By the bell for whoever runs the shop and may open what the notice speaks of."""

import re
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.desk.doctype.notification_log.notification_log import (
	enqueue_create_notification,
	make_notification_logs,
)
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.translate import print_language
from frappe.utils import cstr, validate_email_address

from commera.b2b import visitor_request
from commera.shop_name import write_sender
from commera.side_jobs import leave_or_do

NOTICES_FIELD = "custom_shop_notice_emails"
MAX_ADDRESSES = 10
NOT_A_PERSON = "neoffice_theme.users.not_a_person_reason"


def get_team_language() -> str:
	return frappe.db.get_default("lang") or "en"


@contextmanager
def in_team_language():
	"""Around the words of a notice: written while a buyer pays or in a job, they came in the buyer's language or in English."""
	with print_language(get_team_language()):
		yield


def get_addresses() -> list[str]:
	"""Where the shop reads its notices, each address once."""
	# The database, not the cached settings: an address taken off the list must not be written to again.
	chosen = frappe.get_doc("Commera Settings").get(NOTICES_FIELD)
	return find_addresses(chosen) or find_addresses(visitor_request.read_contact_address())


def find_addresses(text: str | None) -> list[str]:
	return [part for part in split_addresses(text) if is_address(part)]


def clean_addresses(typed: str | None) -> str:
	"""What the merchant typed, each address once; one that is no address is named rather than dropped in silence."""
	found = split_addresses(typed)
	for part in found:
		if not is_address(part):
			frappe.throw(
				_("This is not an email address: {0}").format(frappe.bold(frappe.utils.escape_html(part)))
			)
	if len(found) > MAX_ADDRESSES:
		frappe.throw(_("Give {0} email addresses at most.").format(MAX_ADDRESSES))
	return ", ".join(found)


def split_addresses(text: str | None) -> list[str]:
	found = {}
	for part in filter(None, re.split(r"[,;\s]+", cstr(text))):
		found.setdefault(part.lower(), part)
	return list(found.values())


def is_address(text: str) -> bool:
	return "@" in text and bool(validate_email_address(text))


def tell(
	doctype: str,
	name: str,
	subject: str,
	message: str,
	link: str | None = None,
	about: tuple[str, str] | None = None,
	at_once: bool = False,
) -> None:
	"""`message` is HTML. `link` is what the bell opens when it is not the document in the desk. `about` is what the e-mails
	are kept under, when it is not that document. `at_once` leaves no job: nobody waits for whoever says it."""
	ring(doctype, name, subject, message, link, at_once=at_once)
	mail = {"doctype": doctype, "name": name, "subject": subject, "message": message, "about": about}
	job = {"queue": "short", "enqueue_after_commit": True, "now": frappe.flags.in_test}
	# After the commit: ten addresses do not hold the buyer's page, and what is taken back is not written about.
	leave_or_do(
		"short",
		lambda: frappe.enqueue("commera.shop_notices.send", **job, **mail),
		lambda: send(**mail),
		at_once,
	)


def ring(
	doctype: str,
	name: str,
	subject: str,
	message: str | None = None,
	link: str | None = None,
	once: bool = False,
	at_once: bool = False,
) -> None:
	"""`once`: whoever already has this very notice is not told again."""
	if people := get_people(doctype, name):
		notice = {"type": "Alert", "subject": subject, "document_type": doctype, "document_name": name}
		notice |= {"email_content": message, "link": link}
		same = ["document_type", "document_name", "subject"] if once else None
		leave_or_do(
			"default",
			lambda: enqueue_create_notification(people, notice, dedupe_on=same),
			lambda: make_notification_logs(frappe._dict(notice, dedupe_on=same), people),
			at_once,
		)


def get_people(doctype: str, name: str) -> list[str]:
	from commera.commera_payment_gateways.late_payments import get_store_owners

	if not frappe.db.exists(doctype, name):
		return []
	doc = frappe.get_doc(doctype, name)
	owners = [user for user in get_store_owners() if is_a_person(user)]
	return [user for user in owners if frappe.has_permission(doctype, "read", doc=doc, user=user)]


def is_a_person(user: str) -> bool:
	"""The accounts of an application and of the fiduciary hold these roles too: their phones rang at each order. The ERP
	tells them by their marks; without it, everybody counts."""
	if "neoffice_theme" not in frappe.get_installed_apps():
		return True
	account = frappe.db.get_value("User", user, "*", as_dict=True)
	return frappe.get_attr(NOT_A_PERSON)(account, frappe.get_roles(user)) is None


def send(doctype: str, name: str, subject: str, message: str, about: tuple[str, str] | None = None) -> None:
	addresses = get_addresses()
	if not addresses or not EmailAccount.find_outgoing(match_by_doctype=doctype):
		return
	kept_under = about or (doctype, name)
	for address in addresses:
		# One e-mail each: in one for all, a single dead address marks the whole as failed though the others have it.
		try:
			frappe.sendmail(
				recipients=[address],
				sender=write_sender(),
				subject=subject,
				message=message,
				reference_doctype=kept_under[0],
				reference_name=kept_under[1],
			)
		except Exception:
			frappe.log_error(
				title="A notice of the shop was not sent",
				message=f"{address}\n{frappe.get_traceback()}",
				reference_doctype=doctype,
				reference_name=name,
			)
			frappe.clear_messages()
