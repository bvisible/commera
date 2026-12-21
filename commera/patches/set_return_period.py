# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe.utils import cint


def execute():
	"""The shop migration filled the promised return days only: a return request reads `return_period`."""
	if not frappe.get_meta("Commera Settings").has_field("custom_return_days"):
		return
	promised = cint(frappe.db.get_single_value("Commera Settings", "custom_return_days"))
	if promised and not cint(frappe.db.get_single_value("Commera Settings", "return_period")):
		frappe.db.set_single_value("Commera Settings", "return_period", promised)
