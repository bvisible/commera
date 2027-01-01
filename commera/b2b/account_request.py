# //// Neoffice — added file (no upstream equivalent): the form of b2b/request.html, sent by a visitor.
"""A visitor asks for a business account through the guard of every open form (guest_forms.py). The Neoffice theme files the
request for the shop's team, whose answer makes the account."""

import json

import frappe
from frappe import _
from frappe.utils import cstr, validate_email_address

from commera import guest_forms, neo_storefront_access
from commera.b2b import visitor_request
from commera.localization import url as localized_url
from commera.shop_notices import get_team_language
from commera.storefront import access as storefront_access

# What the form marks with a star, and the longest message it takes.
REQUIRED = (
	"company_name",
	"first_name",
	"last_name",
	"email",
	"address_line1",
	"house_number",
	"pincode",
	"city",
	"country",
)
MESSAGE_MAX = 2000


def name_the_page(context) -> None:
	"""update_website_context: the theme names its older form on the site's sign-in page. Where this shop opens its own,
	both doors lead to the same one."""
	if context.get("b2b_account_request_url") and neo_storefront_access.takes_account_requests():
		context.b2b_account_request_url = localized_url(f"/{neo_storefront_access.ACCOUNT_REQUEST_PATH}")


def send_request(fields: dict, *, token="", elapsed="", captcha="") -> None:
	"""File what a visitor typed for the shop's team. It opens nothing: the account is made when the shop agrees. The same
	silence for everybody: a sending held as a script's, or repeated, is answered like any other."""
	if not (visitor_request.can_request_account() and neo_storefront_access.takes_account_requests()):
		frappe.throw(_("This form is not available."), frappe.DoesNotExistError)
	fields = {name: cstr(value).strip() for name, value in fields.items()}
	fields["email"] = fields["email"].lower()
	if not all(fields[name] for name in REQUIRED):
		frappe.throw(_("Fill in the fields marked with *."))
	if not validate_email_address(fields["email"]):
		frappe.throw(_("Please give a valid email address: the answer is sent there."))
	if len(fields["message"]) > MESSAGE_MAX:
		frappe.throw(_("Your message is too long."))
	person = {
		"email": fields["email"],
		"phone": fields["phone"],
		"full_name": f"{fields['first_name']} {fields['last_name']}",
	}
	seen = guest_forms.check(
		guest_forms.ACCOUNT,
		text=fields["message"],
		# A corrected address, or a request made again after a refusal, is not the same request twice.
		about=json.dumps([fields, cstr(get_refusal(fields["email"]))], sort_keys=True),
		token=token,
		elapsed=elapsed,
		captcha=captcha,
		**person,
	)
	if seen.repeated:
		return
	if seen.reasons:
		subject = _("Request for a pro account: {0}", get_team_language()).format(fields["company_name"])
		guest_forms.hold(seen.reasons, subject=subject, text=describe(fields), **person)
		return
	from neoffice_theme.b2b_requests import file_account_request

	answer = file_account_request(**fields)
	if answer["status"] != "success":
		frappe.throw(answer["reason"])


def get_refusal(email: str):
	"""When the shop refused the request of this address, if it did."""
	return frappe.db.get_value("B2B Account Request", {"email": email, "status": "Rejected"}, "handled_on")


def describe(fields: dict) -> str:
	"""A request held back, as the team reads it among the held messages: everything that was typed."""
	language = get_team_language()
	labels = {
		"company_name": _("Company name", language),
		"tax_id": _("VAT number", language, context="Pro account"),
		"website": _("Website", language, context="Pro account"),
		"email": _("Email address", language, context="Pro account"),
		"phone": _("Phone", language),
	}
	lines = [f"{label}: {fields[name]}" for name, label in labels.items() if fields[name]]
	street = f"{fields['address_line1']} {fields['house_number']}"
	place = f"{fields['pincode']} {fields['city']}"
	lines += [f"{fields['first_name']} {fields['last_name']}", street, place, fields["country"]]
	return "\n".join([*lines, "", fields["message"]]).strip()
