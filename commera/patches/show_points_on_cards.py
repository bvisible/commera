# //// Neoffice — added file (no upstream equivalent)
import frappe

SETTINGS = "Commera Standard Settings"


def execute():
	"""The cards say the points a purchase earns unless the shop switches them off: a site that saved its theme before
	the setting existed has no value for it, which reads as off."""
	if "show_points" not in frappe.db.get_singles_dict(SETTINGS):
		frappe.db.set_single_value(SETTINGS, "show_points", 1, update_modified=False)
