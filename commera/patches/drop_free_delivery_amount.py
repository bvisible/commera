# //// Neoffice — added file (no upstream equivalent)
import frappe

SETTINGS = "Commera Settings"
FIELD = "custom_free_shipping_from"


def execute():
	"""The sum from which a delivery is free is read from the delivery rules alone: the setting that repeated it, for a
	few hours of 22 December 2026, leaves the sites that received it."""
	name = f"{SETTINGS}-{FIELD}"
	if frappe.db.exists("Custom Field", name):
		frappe.delete_doc("Custom Field", name, ignore_permissions=True, force=True)
	frappe.db.delete("Singles", {"doctype": SETTINGS, "field": FIELD})
	frappe.clear_document_cache(SETTINGS, SETTINGS)
