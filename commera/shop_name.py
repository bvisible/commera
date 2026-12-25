# //// Neoffice — added file (no upstream equivalent)
"""What a shop its merchant has not named is called: the site's own name, else its company, never the name of the software."""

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
	from commera import store_frame  # it reads the menus, which load the notifications, which read this name

	details = store_frame.get_shop_details(localization)
	details.name = details.name or get_unnamed_shop_name()
	return details
