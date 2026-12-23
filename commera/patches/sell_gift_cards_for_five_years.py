# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe.utils.data import cint

SETTINGS = "Commera Gift Card Settings"


def execute():
	"""A new card is valid five years unless the shop says otherwise. 0 is no end date, and also what Frappe writes for a
	field left empty: only a shop that sells a card chose it. A card already sold keeps its own date."""
	kept = frappe.db.get_singles_dict(SETTINGS)
	if not cint(kept.get("valid_months")) and not kept.get("gift_card_item"):
		frappe.db.set_single_value(SETTINGS, "valid_months", 60, update_modified=False)
