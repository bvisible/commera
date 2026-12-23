# //// Neoffice — added file (no upstream equivalent): upstream lets an approved wholesale account ask, nobody else.
"""A buyer asks for a quote, with their cart or one product: an ERP quotation the merchant prices and sends (quotes.py).
Who may ask: quote_settings.py. Who it is made to: quote_party.py. Who opens it: quote_access.py."""

import os

import frappe
from frappe import _
from frappe.utils import cint, cstr, validate_phone_number

from commera import guest_forms, guest_gates, shop
from commera.b2b.quote_emails import send_requested
from commera.b2b.quote_party import COMPANY_FIELD, get_account, get_requester
from commera.b2b.quote_settings import EVERYONE, NOBODY, WHOLESALE, get_announced_answer, get_requesters
from commera.b2b.settings import get_wholesale_customer, is_reseller, plain_line
from commera.cart_stock import MAX_CART_LINES
from commera.core import system_user_session
from commera.guest import is_guest
from commera.localization.address_states import normalize_phone
from commera.shopper_auth import validate_single_email

__all__ = ("EVERYONE", "NOBODY", "WHOLESALE", "may_request", "submit_request")

# Where the request comes from, as the merchant reads it.
CART, PRODUCT, SOLD_OUT = "Cart", "Product", "Sold Out Product"
SOURCES = (CART, PRODUCT, SOLD_OUT)

MAX_FILE_BYTES = 10 * 1024 * 1024
OFFICE = (b"PK\x03\x04", b"\xd0\xcf\x11\xe0")
# What a buyer may join, and how such a file begins: a name alone proves nothing, and nothing here runs in a page.
FILE_STARTS = {
	"pdf": (b"%PDF",),
	"jpg": (b"\xff\xd8\xff",),
	"jpeg": (b"\xff\xd8\xff",),
	"png": (b"\x89PNG",),
	"webp": (b"RIFF",),
	"heic": (b"ftyp",),
	"tif": (b"II*\x00", b"MM\x00*"),
	"tiff": (b"II*\x00", b"MM\x00*"),
	"doc": OFFICE,
	"docx": OFFICE,
	"xls": OFFICE,
	"xlsx": OFFICE,
	"ai": (b"%PDF", b"%!PS"),
	"eps": (b"%!PS", b"\xc5\xd0\xd3\xc6"),
	"txt": (),
}


def may_request() -> bool:
	"""Whether the buyer of this page is offered a quote. The buttons and the request itself both ask here."""
	who = get_requesters()
	if who == NOBODY or guest_gates.get_buying_mode() == shop.CATALOGUE:
		return False
	if is_guest():
		# A shop that shows its prices once signed in, or sells to businesses alone, sends a visitor to its sign-in.
		signs_in_first = guest_gates.hides_public_prices() and not guest_gates.shows_no_price()
		return (
			who == EVERYONE
			and not signs_in_first
			and not shop.refuses_visitor_orders()
			and guest_forms.are_offered()
		)
	return who == EVERYONE or is_reseller(get_wholesale_customer())


def get_quote_offer() -> dict:
	"""What the pages of the shop show of the quotes (a Jinja method hooks.py names): whether this reader may ask for
	one, whether the cart is the request itself, and the delay the merchant announces."""
	offered = may_request()
	return {
		"offered": offered,
		"is_cart": offered and guest_gates.has_request_cart(),
		"answer": get_announced_answer() if offered else "",
	}


def submit_request(
	contact: dict | None = None,
	*,
	lines: list[dict] | None = None,
	note: str | None = None,
	needed_by: str | None = None,
	po_no: str | None = None,
	attachment: tuple[str, bytes] | None = None,
	source: str | None = None,
	billing_address: str | None = None,
	shipping_address: str | None = None,
	proof: dict | None = None,
) -> dict:
	"""File the request, write to its buyer and tell the shop. `lines` None: the browser's cart, emptied once asked.
	`proof`: what the page of a visitor joins to it (guest_forms.py)."""
	from commera.b2b.quotes import quote_display_id, read_request, submit_quote_request

	if not may_request():
		raise frappe.PermissionError
	if lines and len(lines) > MAX_CART_LINES:
		frappe.throw(_("A cart holds at most {0} lines.").format(MAX_CART_LINES))
	contact = check_contact(contact or {})
	if attachment:
		check_file(*attachment)
	asked = read_request(lines, po_no=po_no, needed_by=needed_by, buyer_note=note)
	# Last, once nothing is left to correct: the guard answers « already sent » to the same words sent again.
	if is_guest() and not is_a_person(contact, asked, attachment, proof or {}):
		forget_cart(asked)
		return {"name": None, "display_id": None, "email": contact["email"]}
	requester = get_requester(contact)
	quotation = submit_quote_request(
		requester=requester,
		asked=asked,
		source=source if source in SOURCES else (CART if lines is None else PRODUCT),
		billing_address=billing_address,
		shipping_address=shipping_address,
	)
	if attachment:
		attach_file(quotation, *attachment)
	for title, tell in (
		("Quote request: no copy to the buyer", send_requested),
		("Quote request: the shop was not told", tell_the_shop),
	):
		try:
			tell(quotation)
		except Exception:
			# The request is filed: a mail server that refuses must not make the buyer ask twice.
			frappe.log_error(title, frappe.get_traceback())
			frappe.clear_messages()
	return {
		"name": quotation.name,
		"display_id": quote_display_id(quotation.name),
		"email": quotation.contact_email,
	}


def is_a_person(contact: dict, asked, attachment: tuple | None, proof: dict) -> bool:
	"""False: nothing is filed. The same request twice is kept once; one that looks like a script's waits among the
	site's held messages, with its lines. Whoever sent it reads what everybody reads."""
	who = {key: contact[key] for key in ("email", "phone", "full_name")}
	seen = guest_forms.check(
		guest_forms.QUOTE,
		text=asked.note,
		about=" ".join(f"{line['item_code']}:{line['qty']}" for line in asked.lines),
		**who,
		**{key: cstr(proof.get(key)) for key in ("token", "elapsed", "captcha")},
	)
	if seen.reasons and not seen.repeated:
		guest_forms.hold(
			seen.reasons,
			subject=_("Quote request from {0}").format(contact["company"] or contact["full_name"]),
			text=write_out(contact, asked, attachment),
			**who,
		)
	return not (seen.repeated or seen.reasons)


def write_out(contact: dict, asked, attachment: tuple | None) -> str:
	"""A held request is a message: its lines are in the text, and its file is not kept."""
	names = dict(
		frappe.get_all(
			"Item",
			filters={"name": ("in", [line["item_code"] for line in asked.lines])},
			fields=["name", "item_name"],
			as_list=True,
		)
	)
	rows = [f"{line['qty']} \u00d7 {names.get(line['item_code'], line['item_code'])}" for line in asked.lines]
	if contact["company"]:
		rows.append(_("Company: {0}").format(contact["company"]))
	if asked.needed_by:
		rows.append(_("Needed by {0}").format(frappe.utils.formatdate(asked.needed_by)))
	if attachment:
		rows.append(_("File not kept: {0}").format(plain_line(attachment[0])))
	return "\n".join([*rows, "", asked.note]).strip()


def forget_cart(asked) -> None:
	from commera.b2b.quotes import clear_requested_cart

	if asked.cart:
		clear_requested_cart(asked.cart.get_selected_lines(), frappe.session.user)


def check_contact(contact: dict) -> dict:
	"""What the buyer typed, without markup. A signed-in buyer's address is the one of their account."""
	values = {key: plain_line(contact.get(key)) for key in ("full_name", "company", "email", "phone")}
	for key, label in (("full_name", _("Your name")), ("company", _("Company"))):
		if len(values[key]) > 140:
			frappe.throw(_("{0}: use at most 140 characters.").format(label))
	if not is_guest():
		values["email"] = get_account(values).email
		values["full_name"] = values["full_name"] or frappe.utils.get_fullname(frappe.session.user)
	if not values["full_name"]:
		frappe.throw(_("Please enter your name."))
	values["email"] = values["email"].lower()
	validate_single_email(values["email"])
	if values["phone"]:
		values["phone"] = normalize_phone(values["phone"]) or ""
		if values["phone"] and not validate_phone_number(values["phone"]):
			frappe.throw(_("Please enter a valid phone number."))
	return values


def check_file(name: str, content: bytes) -> None:
	if len(content) > MAX_FILE_BYTES:
		frappe.throw(
			_("This file is too large: {0} MB at most.").format(max(MAX_FILE_BYTES // (1024 * 1024), 1))
		)
	extension = os.path.splitext(cstr(name))[1].lower().lstrip(".")
	starts = FILE_STARTS.get(extension)
	if (
		starts is None
		or not begins_as(extension, starts, content)
		or (extension == "pdf" and not is_plain_pdf(content))
	):
		frappe.throw(
			_("This file cannot be sent. Choose a PDF, a picture, or a Word, Excel or text document.")
		)


def is_plain_pdf(content: bytes) -> bool:
	"""Frappe refuses a PDF that runs a script when it is filed, and fails on one cut short: both are said here, before
	the request is made."""
	from frappe.utils.pdf import pdf_contains_js

	try:
		return not pdf_contains_js(content)
	except Exception:
		return False


def begins_as(extension: str, starts: tuple[bytes, ...], content: bytes) -> bool:
	if extension == "txt":
		return b"\x00" not in content and not content.lstrip().startswith(b"<")
	if extension == "heic":
		return content[4:8] == b"ftyp"
	if extension == "webp":
		return content[:4] == b"RIFF" and content[8:12] == b"WEBP"
	return content.startswith(starts)


def attach_file(quotation, name: str, content: bytes) -> None:
	with system_user_session():
		frappe.get_doc(
			{
				"doctype": "File",
				"file_name": os.path.basename(cstr(name))[-120:],
				"attached_to_doctype": quotation.doctype,
				"attached_to_name": quotation.name,
				"is_private": 1,
				"content": content,
			}
		).insert(ignore_permissions=True)


def get_attachments(quotation) -> list[dict]:
	"""The buyer's files, for the merchant; a revised quote carries those of the first one (frappe copies them)."""
	files = frappe.get_all(
		"File",
		filters={"attached_to_doctype": quotation.doctype, "attached_to_name": quotation.name},
		fields=["file_name", "file_url", "file_size"],
		order_by="creation asc",
	)
	return [{"name": row.file_name, "url": row.file_url, "size": cint(row.file_size)} for row in files]


def tell_the_shop(quotation) -> None:
	person = ", ".join(
		part
		for part in (quotation.contact_display, quotation.contact_email, quotation.contact_mobile)
		if part
	)
	rows = [person, *(f"{cint(row.qty)} \u00d7 {cstr(row.item_name)}" for row in quotation.items)]
	if note := cstr(quotation.get("commera_b2b_buyer_note")):
		rows.append(note)
	subject = _("Quote request from {0}").format(get_who(quotation))
	notify_owners(quotation, subject, rows, _("Answer the request"))


def get_who(quotation) -> str:
	return cstr(quotation.get(COMPANY_FIELD)) or cstr(quotation.contact_display) or quotation.customer_name


def notify_owners(quotation, subject: str, rows: list[str], action: str) -> None:
	"""The bell and an e-mail to those who run the shop; both open the quote where it is answered."""
	from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
	from frappe.email.doctype.email_account.email_account import EmailAccount

	from commera.commera_payment_gateways.late_payments import get_store_owners

	owners = get_store_owners()
	if not owners:
		return
	link = frappe.utils.get_url(f"/commera/quotes/{quotation.name}")
	escape = frappe.utils.escape_html
	message = [escape(row).replace("\n", "<br>") for row in rows]
	message.append(f'<a href="{escape(link)}">{escape(action)}</a>')
	with system_user_session():
		enqueue_create_notification(
			owners,
			{
				"type": "Alert",
				"subject": subject,
				"document_type": quotation.doctype,
				"document_name": quotation.name,
				"link": link,
			},
		)
		recipients = frappe.get_all(
			"User", filters={"name": ("in", owners), "email": ("is", "set")}, pluck="email"
		)
		if not recipients or not EmailAccount.find_outgoing(match_by_doctype=quotation.doctype):
			return
		frappe.sendmail(
			recipients=recipients,
			subject=subject,
			message="".join(f"<p>{row}</p>" for row in message),
			reference_doctype=quotation.doctype,
			reference_name=quotation.name,
		)
