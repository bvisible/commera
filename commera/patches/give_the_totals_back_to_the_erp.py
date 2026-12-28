# //// Neoffice — added file (no upstream equivalent)
"""The shop showed the rounded total and the amount in words of quotations and orders whatever the client had chosen in the ERP:
where Global Defaults hides them, they are hidden again. Not by its own functions, which write six other documents too."""

import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.utils import cint

DOCTYPES = ("Quotation", "Sales Order")
# What the shop wrote, and the choice of Global Defaults that hides it.
CHOICES = {
	"base_rounded_total": "disable_rounded_total",
	"rounded_total": "disable_rounded_total",
	"in_words": "disable_in_words",
}


def execute():
	hidden = [
		field
		for field, choice in CHOICES.items()
		if cint(frappe.db.get_single_value("Global Defaults", choice))
	]
	shown = {
		"doc_type": ["in", DOCTYPES],
		"field_name": ["in", hidden],
		"property": ["in", ("hidden", "print_hide")],
		"value": "0",
		# What a person wrote in Customize Form is not the system's: it stays.
		"is_system_generated": 1,
	}
	for setter in frappe.get_all(
		"Property Setter", filters=shown, fields=["doc_type", "field_name", "property"]
	):
		make_property_setter(
			setter.doc_type,
			setter.field_name,
			setter.property,
			"1",
			"Check",
			validate_fields_for_doctype=False,
		)
