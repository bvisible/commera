# //// Neoffice — added file (no upstream equivalent). The link of a finished catalogue, and the e-mail that carries it.
"""The table keeps the hash of the secret to find a catalogue by, and the secret encrypted, so that its owner copies it again.
A file that holds what the reseller pays never gets a link, and nothing is sent by itself."""

import base64
import hashlib
import re
import secrets
from email.utils import formataddr

import frappe
from frappe import _
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.utils import add_days, add_to_date, get_datetime, getdate, now_datetime, nowdate
from frappe.utils.password import remove_encrypted_password

from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.partner_api.catalogue import in_shop, site_url
from commera.commera_b2b.reseller_catalogues import CATALOGUE, access, book, brand, lines, making, profile
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.sdk.format import date as write_day

DAYS = (7, 14, 30)
DEFAULT_DAYS = 14
SHOWN_PRICES = (lines.SELLING, lines.NO_PRICE)
# never /shared-catalogue: the former shop answers that address first, wherever both are installed
ADDRESS = "reseller-catalogue"
MAILS_A_DAY, MAILS_TO_ONE = 20, 3
MAX_MESSAGE = 500
OPENED_EVERY_MINUTES = 60
LOGO, COVER = "logo.png", "cover.jpg"
# An address in the reseller's words would travel under the shop's name. Their own e-mail address is not one.
ENDINGS = "com|net|org|info|biz|io|co|me|app|shop|site|online|link|xyz|top|eu|ch|li|fr|de|it|at|uk|es|be|nl"
WEB_ADDRESS = re.compile(
	rf"https?:|www\.|\b[\w-]+\.[a-z]{{2,24}}/|(?<![@\w.-])[\w-]+(?:\.[\w-]+)*\.(?:{ENDINGS})\b", re.IGNORECASE
)


def make_secret() -> str:
	return secrets.token_urlsafe(24)


def digest(secret: str) -> str:
	return hashlib.sha256(secret.encode()).hexdigest()


def can_share(row) -> bool:
	return row.status == making.READY and row.prices in SHOWN_PRICES


def is_alive(row) -> bool:
	return bool(row.share_hash and row.share_until and getdate(row.share_until) >= getdate(nowdate()))


def require_sharable(customer: str, name) -> frappe._dict:
	row = making.find(customer, name)
	frappe.db.get_value(CATALOGUE, row.name, "name", for_update=True)
	if row.status != making.READY:
		raise Refused("not_ready")
	if not can_share(row):
		raise Refused("holds_costs")
	return row


def open_link(customer: str, name, days=None, renew: bool = False) -> None:
	"""Give the catalogue a link for `days`. One that lives keeps its address, unless `renew` asks for another."""
	days = DEFAULT_DAYS if days in (None, "") else days
	if str(days) not in map(str, DAYS):
		raise Refused("bad_days")
	row = require_sharable(customer, name)
	doc = frappe.get_doc(CATALOGUE, row.name)
	if renew or not is_alive(row):
		doc.share_token = make_secret()
		doc.share_hash = digest(doc.share_token)
		doc.share_opened_on = None
	doc.share_days = int(days)
	# never past the day the catalogue itself goes
	last = getdate(add_days(row.creation, making.KEEP_DAYS))
	doc.share_until = min(getdate(add_days(nowdate(), int(days))), last)
	doc.flags.ignore_permissions = True
	doc.save()


def close_link(name: str) -> None:
	"""The address answers "no longer open" from now on, whoever holds it."""
	frappe.db.set_value(
		CATALOGUE,
		name,
		{"share_hash": None, "share_until": None, "share_opened_on": None, "share_token": None},
	)
	remove_encrypted_password(CATALOGUE, name, "share_token")


def get_address(row) -> str | None:
	"""The link, for its owner alone."""
	if not is_alive(row):
		return None
	secret = frappe.get_doc(CATALOGUE, row.name).get_password("share_token", raise_exception=False)
	if not secret:
		return None
	with in_shop(row.shop):
		return site_url(f"{ADDRESS}/{secret}")


def find(secret: str) -> frappe._dict | None:
	"""The catalogue behind an address, or None: never was, ended, closed, or its owner lost the access."""
	row = frappe.db.get_value(CATALOGUE, {"share_hash": digest(secret)}, "*", as_dict=True)
	if not row or not is_alive(row) or not can_share(row) or not access.is_open(row.customer):
		return None
	return row


def record_opening(row) -> None:
	"""To the hour: a page that is read is not a page that writes at each reading."""
	last = row.share_opened_on
	if last and get_datetime(last) > add_to_date(now_datetime(), minutes=-OPENED_EVERY_MINUTES):
		return
	frappe.db.set_value(CATALOGUE, row.name, "share_opened_on", now_datetime(), update_modified=False)
	frappe.db.commit()  # nosemgrep: a GET is never committed by Frappe


# ---------------------------------------------------------------------------------------------
# The e-mail


def clean_message(message) -> str:
	message = str(message or "").replace("\r\n", "\n").replace("\r", "\n").strip()
	if len(message) > MAX_MESSAGE:
		raise Refused("message_too_long", MAX_MESSAGE)
	if brand.CONTROL.search(message):
		raise Refused("unreadable")
	if WEB_ADDRESS.search(message):
		raise Refused("message_with_link")
	return message


def send(customer: str, name, to, message=None) -> None:
	"""The link to one address, in the reseller's name; a reply goes to them. Opens the link when there is none."""
	to = str(to or "").strip()
	if len(to) > 140 or not brand.EMAIL.fullmatch(to):
		raise Refused("bad_email")
	message = clean_message(message)
	row = require_sharable(customer, name)
	if counter.hit("catalogue-mails", customer, 86400)[0] > MAILS_A_DAY:
		raise Refused("mail_limit", MAILS_A_DAY)
	one = hashlib.sha256(f"{customer}:{to.lower()}".encode()).hexdigest()
	if counter.hit("catalogue-mails-to", one, 86400)[0] > MAILS_TO_ONE:
		raise Refused("mail_limit_to", MAILS_TO_ONE)
	if not is_alive(row):
		open_link(customer, name)
		row = making.find(customer, name)
	send_mail(row, to, message)


def send_mail(row, to: str, message: str) -> None:
	from commera.notifications import put_in_shop_frame, send_in_shop_frame

	kept = profile.read(row.customer)
	name = kept.brand_name or row.customer
	pictures = {LOGO: kept.logo, COVER: row.face}
	pictures = {file: base64.b64decode(content) for file, content in pictures.items() if content}
	subject = _("{0}: {1}", context="Subject: the reseller's brand, their catalogue").format(name, row.title)
	content = frappe.render_template(
		"templates/reseller_catalogues/mail.html",
		{
			"message": message,
			"title": row.title,
			"about": f"{book.say_count(row.products)}, {row.format}",
			"address": get_address(row),
			"until": write_day(row.share_until, "long"),
			"colour": kept.primary_colour,
			"ink": brand.get_ink_on(kept.primary_colour),
			"cover": COVER if COVER in pictures else None,
		},
	)
	framed = put_in_shop_frame(content, subject, describe_sender(kept, name, LOGO in pictures))
	said = list(frappe.local.message_log or [])
	try:
		send_in_shop_frame(
			to,
			subject,
			framed.replace(f'src="{LOGO}"', f'embed="{LOGO}"'),  # the frame writes the address of a logo
			sender=get_sender(name),
			reply_to=kept.contact_email or frappe.db.get_value("User", frappe.session.user, "email"),
			inline_images=[{"filename": file, "filecontent": raw} for file, raw in pictures.items()],
			reference_doctype=CATALOGUE,
			reference_name=row.name,
		)
	except Exception:
		frappe.log_error("Reseller catalogue: e-mail not sent", frappe.get_traceback())
		raise Refused("mail_failed") from None
	finally:
		frappe.local.message_log = said  # the mail server's own words are the shop's business


def describe_sender(kept, name: str, has_logo: bool) -> dict:
	"""The frame of the shop's e-mails with the reseller's name in place of the shop's."""
	return {
		"name": name,
		"initial": name[:1].upper(),
		"logo": LOGO if has_logo else None,
		"url": to_web(kept.contact_website),
		"legal_name": name,
		"address": ", ".join((kept.contact_address or "").splitlines()),
		"tax_id": kept.vat_number or None,
	}


def to_web(website: str | None) -> str | None:
	if not website:
		return None
	return website if website.lower().startswith(("http://", "https://")) else f"https://{website}"


def get_sender(name: str) -> str | None:
	"""The shop's outgoing address under the reseller's name: the address stays one the shop may write from."""
	account = EmailAccount.find_outgoing(match_by_doctype=CATALOGUE)
	return formataddr((name, account.email_id)) if account and account.email_id else None
