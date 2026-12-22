# //// Neoffice — added file (no upstream equivalent): a visitor asks for a business account.
"""A shop for businesses opens its accounts on request. The request itself is filed by the Neoffice theme (it keeps
the commercial register lookup and tells the shop's team), so the shop offers the form only where the theme is there."""

import frappe

THEME_APP = "neoffice_theme"


def theme_installed() -> bool:
	return THEME_APP in frappe.get_installed_apps()


def can_request_account() -> bool:
	"""A visitor may ask for a business account where something files and answers the request."""
	return theme_installed()
