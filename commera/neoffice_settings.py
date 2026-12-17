# //// Neoffice — added file (no upstream equivalent)
"""The shop's door in the gear of the website space (neoffice_theme, hook `neoffice_document_settings_sections`):
the settings of the shop's product lists are in the dashboard, and the owner of a website finds the way from there."""

import frappe
from frappe import _

from commera.api.permission import has_app_permission

# The kinds of document the website space's lists open on (its gear and its lists' own buttons).
DOCTYPES = ("Website Profile", "Website Item")
SCRIPT = "/assets/commera/js/neoffice_shop_settings.js"


def document_settings_sections(doctype: str) -> list[dict]:
	"""The subject added to the settings window of the website space, in the shape of the theme's `_section`."""
	if doctype not in DOCTYPES or not has_app_permission(frappe.session.user):
		return []
	return [
		{
			"key": "shop_product_list",
			"title": _("Your shop's product list"),
			"text": _("Where the filters sit, which ones show, and how many products a row holds."),
			"fields": [],
			"actions": [
				{
					"kind": "open",
					"script": SCRIPT,
					"open": "commera.open_product_list_settings",
					"label": _("Open the product list settings"),
				},
				{
					"kind": "open",
					"script": SCRIPT,
					"open": "commera.open_shop_themes",
					"label": _("Open the shop themes"),
				},
			],
			"restricted": 0,
		}
	]
