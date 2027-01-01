# //// Neoffice — added file (no upstream equivalent)
"""What a shop its merchant has not named is called: the site's own name, else its company, never the name of the software.
And the name its e-mails leave under."""

from email.utils import formataddr

import frappe
from frappe.utils.data import cstr

SOFTWARE = {"", "frappe", "erpnext", "neoffice", "commera"}


def get_unnamed_shop_name() -> str:
	site = cstr(frappe.get_cached_doc("Website Settings").app_name).strip()
	if site.casefold() not in SOFTWARE:
		return site
	company = frappe.get_cached_doc("Commera Settings").company
	return cstr(company or frappe.defaults.get_global_default("company"))


def get_shop_details(localization=None) -> frappe._dict:
	"""Upstream's, with a name for a shop its merchant has not named: page titles, search, API."""
	from commera.storefront import (
		frame as store_frame,  # it reads the menus, which load the notifications, which read this name
	)

	details = store_frame.get_shop_details(localization)
	details.name = details.name or get_unnamed_shop_name()
	return details


def write_sender(name: str | None = None) -> str | None:
	"""Who an e-mail of the shop comes from: `name`, else the shop, at the address the site already writes from. Without it
	the ERP writes the name of the company, beside the logo and the words of a shop that may have a name of its own."""
	if not name:
		from commera.storefront.access import get_store_name  # it reads this module

		name = get_store_name()
	# the address our `frappe.sendmail` writes from, whatever the sender it is given: only the name changes
	address = frappe.db.get_value("Email Account", {"default_outgoing": 1, "enable_outgoing": 1}, "email_id")
	return formataddr((name, address)) if name and address else None
