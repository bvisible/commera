# //// Neoffice — added file (no upstream equivalent).
import frappe

from commera.localization.languages import FALLBACK_LANGUAGE
from commera.migrate import seed_default_storefront_language

SETTINGS = "Commera Settings"
ROWS = "Commera Storefront Language"
# What seed_storefront_languages wrote before it took the site's language.
UPSTREAM_SEED = [("en", 1), ("ar", 1)]


def execute():
	"""Give a shop still on upstream's English and Arabic the site's own language; one somebody set is left alone."""
	site_language = frappe.get_system_settings("language") or FALLBACK_LANGUAGE
	if site_language.partition("-")[0] in ("en", "ar"):
		return
	rows = frappe.get_all(
		ROWS, filters={"parent": SETTINGS}, fields=["language", "published"], order_by="idx asc"
	)
	if [(row.language, row.published) for row in rows] != UPSTREAM_SEED:
		return
	if frappe.db.get_single_value(SETTINGS, "default_storefront_language") != "en":
		return
	frappe.db.delete(ROWS, {"parent": SETTINGS})
	seed_default_storefront_language()
