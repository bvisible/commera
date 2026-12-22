# //// Neoffice — added file (no upstream equivalent)
"""What the webshop said of its stock, kept on the product page of a shop taken over from it.
The choice lives in the page's layout, as the theme editor saves it: one the merchant made there is never changed."""

import frappe
from frappe.utils import cint

from commera.shop_themes.doctype.shop_theme.shop_theme import build_theme_context
from commera.shop_themes.section_text import apply_overlays, is_overlay
from commera.shop_themes.sections import get_theme_json

LAYOUT, THEME, PAGE = "Theme Layout", "Commera Standard", "product"
SECTION = "main_product"
LAYOUT_FIELDS = ("published_layout", "draft_layout")


def get_stock_settings(webshop: dict) -> dict:
	"""The settings of the product page that show the stock as the webshop did."""
	if not cint(webshop.get("show_stock_availability")):
		return {"stock_display": "nothing"}
	if cint(webshop.get("show_quantity_in_website")):
		return {"stock_display": "exact_quantity"}
	# The webshop never counted down.
	return {"stock_display": "in_stock", "low_stock": 0}


def copy_stock_display(journal: dict, webshop: dict) -> dict:
	if "show_stock_availability" not in webshop or not frappe.db.exists("Shop Theme", THEME):
		return {}
	wanted = get_stock_settings(webshop)
	saved = frappe.db.get_value(
		LAYOUT, {"theme": THEME, "page": PAGE}, ["name", *LAYOUT_FIELDS], as_dict=True
	)
	published = frappe.parse_json(saved.published_layout) if saved and saved.published_layout else None
	if published is None or is_overlay(published):
		published = get_standard_layout(published)
	if not add_missing(published, wanted):
		return {}
	changes = {"published_layout": frappe.as_json(published)}
	# A draft goes live as it is: without the setting it would bring the new shop's back.
	draft = frappe.parse_json(saved.draft_layout) if saved and saved.draft_layout else None
	if draft and add_missing(draft, wanted):
		changes["draft_layout"] = frappe.as_json(draft)
	if saved:
		old = {fieldname: saved[fieldname] for fieldname in changes}
		journal.setdefault("stock_display", {"layout": saved.name, "old": old})
		frappe.db.set_value(LAYOUT, saved.name, changes)
	else:
		layout = frappe.get_doc(doctype=LAYOUT, theme=THEME, page=PAGE, **changes)
		layout.insert(ignore_permissions=True)
		journal.setdefault("stock_display", {"layout": layout.name, "old": None})
	return wanted


def get_standard_layout(overlay: dict | None) -> dict:
	"""The theme's own page, under the translations saved over it."""
	theme_dirs = build_theme_context(THEME)["dirs"]
	layout = frappe.parse_json(frappe.as_json(get_theme_json(theme_dirs, f"layouts/{PAGE}.json")))
	return apply_overlays(theme_dirs, layout, [overlay]) if overlay else layout


def add_missing(layout: dict, wanted: dict) -> bool:
	"""True when the layout changed: a page whose stock display was chosen keeps it."""
	changed = False
	for section in layout.get("sections") or []:
		settings = section.get("settings") or {}
		if section.get("type") != SECTION or "stock_display" in settings:
			continue
		section["settings"] = {**settings, **wanted}
		changed = True
	return changed


def undo_stock_display(journal: dict) -> bool:
	if not (kept := journal.pop("stock_display", None)) or not frappe.db.exists(LAYOUT, kept["layout"]):
		return False
	if kept["old"] is None:
		frappe.delete_doc(LAYOUT, kept["layout"], ignore_permissions=True, force=True)
	else:
		frappe.db.set_value(LAYOUT, kept["layout"], kept["old"])
	return True
