# //// Neoffice — added file (no upstream equivalent)
"""A Website Item follows its Item: renamed, filed elsewhere or disabled in the ERP, it is so in the shop too.

Taken over from the webshop on 2026-12-24 (its crud_events/item/update_website_item.py and unpublish_website_item.py,
which call this module now). While the webshop is installed, its own hooks do the work; the events below take it up the
day it is not."""

import frappe

from commera.webshop_catalog.website_items import has_website_items

MIRRORED_FIELDS = (
	"item_name",
	"item_group",
	"stock_uom",
	"brand",
	"description",
	"item_condition",
	"condition_grade",
	"condition_of_item",
	"condition_details",
)


def on_item_update(doc, method=None):
	if is_ours_to_do():
		follow_item(doc)


def on_item_deleted(doc, method=None):
	if is_ours_to_do():
		take_deleted_item_off_sale(doc)


def is_ours_to_do() -> bool:
	"""The webshop hooks the same events: done twice, each saved item would save its Website Item twice."""
	return "webshop" not in frappe.get_installed_apps() and has_website_items()


def follow_item(doc, method=None):
	"""Save the Website Item with what changed on its Item; an item disabled goes off sale, enabled again it returns."""
	website_item = frappe.db.exists("Website Item", {"item_code": doc.item_code})
	before = doc.get_doc_before_save()
	if not website_item or not before:
		return
	meta = frappe.get_meta("Website Item")
	changed = {
		field: doc.get(field)
		for field in MIRRORED_FIELDS
		# The state of a used unit is on the Item only where the webshop put it: what somebody changes there still counts.
		if before.get(field) != doc.get(field) and meta.has_field(field)
	}
	if before.get("disabled") != doc.get("disabled"):
		changed["published"] = not doc.get("disabled")
	if not changed:
		return
	website_item_doc = frappe.get_doc("Website Item", website_item)
	website_item_doc.update(changed)
	# With the authority the item was saved with: whoever may change an item may hold no right on the shop.
	website_item_doc.flags.ignore_permissions = doc.flags.ignore_permissions
	website_item_doc.save()


def take_deleted_item_off_sale(doc, method=None) -> list:
	"""An Item deleted by force skips the link check: its Website Items are unpublished, and kept for the staff to
	delete or relink. Returns those taken off."""
	rows = frappe.get_all(
		"Website Item", filters={"item_code": doc.name, "published": 1}, fields=["name", "item_group"]
	)
	for row in rows:
		# Written straight: saving the Website Item would read its Item, which no longer exists.
		frappe.db.set_value("Website Item", row.name, "published", 0, update_modified=False)
	return rows
