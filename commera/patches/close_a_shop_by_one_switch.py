# //// Neoffice — added file (no upstream equivalent)
"""A shop closes and opens by one switch (closure.py): two choices of the old maintenance go with their fields. Its hour now
opens the shop: one only announced, and past, is forgotten, or a shop its merchant left closed would open by itself."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import delete_custom_fields
from frappe.utils import cint, get_datetime, now_datetime

from commera.closure import OF_ALL, OF_THE_OLD_SHOP
from commera.webshop_catalog.fields import is_ours

SETTINGS = "Commera Settings"
RETIRED = ("custom_maintenance_staff_kept_out", "custom_maintenance_to_login")


def execute():
	for doctype, (switch, _message, hour) in (
		(SETTINGS, OF_ALL),
		("Webshop Settings", OF_THE_OLD_SHOP),
	):
		if not frappe.db.exists("DocType", doctype):
			continue
		kept = frappe.db.get_singles_dict(doctype)
		if cint(kept.get(switch)) and kept.get(hour) and get_datetime(kept[hour]) <= now_datetime():
			frappe.db.set_single_value(doctype, hour, None)
	ours = [{"fieldname": field} for field in RETIRED if is_ours(SETTINGS, field)]
	if ours:
		delete_custom_fields({SETTINGS: ours})
	frappe.db.delete("Singles", {"doctype": SETTINGS, "field": ("in", RETIRED)})
	frappe.clear_cache(doctype=SETTINGS)
