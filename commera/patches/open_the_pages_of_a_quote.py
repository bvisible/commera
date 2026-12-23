# //// Neoffice — added file (no upstream equivalent)
import frappe

from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import (
	clear_settings_cache,
	seed_default_routes,
)

ROUTES = {"parent": "Shop Theme Settings", "parenttype": "Shop Theme Settings"}
CODES = r"^cart/(?!checkout$|recover$)(?P<codes>.+)$"


def execute():
	"""The page that asks for a quote gets its address, and a quote opens by the link of its e-mail.
	seed_default_routes only adds the missing patterns: the two that change are rewritten here."""
	for pattern, values in (
		(CODES, {"url_pattern": CODES.replace("recover$", "recover$|quote$")}),
		("^account/quotes/detail$", {"requires_auth": 0}),
	):
		frappe.db.set_value(
			"Shop Themed Route", {**ROUTES, "url_pattern": pattern}, values, update_modified=False
		)
	frappe.clear_document_cache("Shop Theme Settings", "Shop Theme Settings")
	clear_settings_cache()
	seed_default_routes()
