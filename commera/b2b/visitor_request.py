# //// Neoffice — added file (no upstream equivalent): a visitor asks for a business account.
"""A shop for businesses opens its accounts on request. The request itself is filed by the Neoffice theme (it keeps
the commercial register lookup and tells the shop's team), so the shop offers the form only where the theme is there."""

import re

import frappe
from frappe import _
from frappe.utils import cstr, validate_email_address

THEME_APP = "neoffice_theme"
# Whom the shop wants told of a request (a custom field of Commera Settings, read by the theme when one is filed).
ADDRESSES_FIELD = "custom_account_request_emails"
MAX_ADDRESSES = 10


def theme_installed() -> bool:
	return THEME_APP in frappe.get_installed_apps()


def can_request_account() -> bool:
	"""A visitor may ask for a business account where something files and answers the request."""
	return theme_installed()


def read_contact_address() -> str | None:
	"""The address the contact form writes to: a request goes there while the shop has chosen none."""
	if not theme_installed():
		return None
	from neoffice_theme.website_messages import owner_address

	return owner_address() or None


def clean_addresses(typed) -> str:
	"""What the merchant typed, each address once; one that is no address is named rather than dropped in silence."""
	found = {}
	for part in re.split(r"[,;\s]+", cstr(typed).strip()):
		if not part:
			continue
		if not validate_email_address(part):
			frappe.throw(
				_("This is not an email address: {0}").format(frappe.bold(frappe.utils.escape_html(part)))
			)
		found.setdefault(part.lower(), part)
	if len(found) > MAX_ADDRESSES:
		frappe.throw(_("Give {0} email addresses at most.").format(MAX_ADDRESSES))
	return ", ".join(found.values())
