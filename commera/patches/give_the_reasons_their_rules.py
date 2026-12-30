# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe import _

from commera.orders.return_requests import DEFAULT_REASONS, get_rules
from commera.webshop_catalog.fields import install_fields


def execute():
	"""A shop that had its reasons already: ours take the rules a new shop starts with. One it wrote stays a refund the buyer sends
	at their own cost, as it was, until the merchant says otherwise."""
	install_fields("returns", "trust_items")
	languages = {"en", frappe.db.get_single_value("System Settings", "language")} - {None, ""}
	ours = {_(reason.msg, lang=lang): reason.msg for reason in DEFAULT_REASONS for lang in languages}
	for row in frappe.get_all(
		"Return Reason",
		{"parent": "Commera Settings", "parenttype": "Commera Settings"},
		["name", "display_name"],
	):
		if row.display_name in ours:
			frappe.db.set_value("Return Reason", row.name, get_rules(ours[row.display_name]))
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
