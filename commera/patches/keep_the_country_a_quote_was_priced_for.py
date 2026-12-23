# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from commera.b2b import quote_destination
from commera.commera_b2b.customizations import CUSTOM_FIELDS


def execute():
	"""A quote already sent was priced for the address it has: `before_submit` writes it on the next ones. The field arrives
	with after_migrate, after the patches: it is made here."""
	create_custom_fields({"Quotation": CUSTOM_FIELDS["Quotation"]})
	# Submitted at the desk, it stays « Requested ».
	sent = {
		"docstatus": 1,
		"commera_b2b_quote_status": ("in", ("Requested", "Quoted")),
		quote_destination.PRICED_FIELD: ("is", "not set"),
	}
	for name in frappe.get_all("Quotation", filters=sent, pluck="name"):
		quotation = frappe.get_doc("Quotation", name)
		quote_destination.keep_priced_country(quotation)
		if country := quotation.get(quote_destination.PRICED_FIELD):
			quotation.db_set(quote_destination.PRICED_FIELD, country, update_modified=False)
