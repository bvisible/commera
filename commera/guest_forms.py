# //// Neoffice — added file (no upstream equivalent): the forms of the shop a visitor without an account may send.
"""One anti-robot for every open form, the one of the site's messages in the Neoffice theme; the shop keeps no second one.
Without the theme nothing receives them: the shop then offers none (`are_offered`)."""

import frappe
from frappe import _

from commera.b2b.visitor_request import theme_installed

QUESTION, QUOTE, ACCOUNT = "commera:question", "commera:quote", "commera:account"
FORMS = (QUESTION, QUOTE, ACCOUNT)


def are_offered() -> bool:
	return theme_installed()


def open_form(form: str) -> dict:
	"""What the page takes when a visitor opens `form`: its signed token, the name of the field only a script fills, and
	the public key of Cloudflare's check when the site has switched it on."""
	if form not in FORMS or not are_offered():
		frappe.throw(_("This form is not available."), frappe.DoesNotExistError)
	from neoffice_theme.website_messages import open_guest_form

	return open_guest_form(form)


def check(form: str, *, text, email="", phone="", full_name="", about="", token="", elapsed="", captcha=""):
	"""{repeated, reasons}: `repeated`, answer yes and keep nothing; `reasons`, give them to `hold` and answer yes too.
	Called once, before anything is written. Raises TooManyRequestsError past what one person may send."""
	from neoffice_theme.website_messages import SHOP_LIMITS, check_guest_form

	return check_guest_form(
		form,
		text=text,
		address=email,
		phone=phone,
		full_name=full_name,
		about=about,
		token=token,
		elapsed=elapsed or "",
		captcha=captcha,
		limits=SHOP_LIMITS,
	)


def hold(reasons: list[str], *, subject, text, email="", phone="", full_name="") -> None:
	"""A sending that looks like a script's waits among the site's held messages: no email leaves, and the merchant
	says there whether a person wrote it."""
	from neoffice_theme.website_messages import hold_guest_form

	hold_guest_form(reasons, subject=subject, text=text, address=email, phone=phone, full_name=full_name)
