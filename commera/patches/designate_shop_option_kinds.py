# //// Neoffice — added file (no upstream equivalent)

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from commera.commera_ecommerce.customizations import CUSTOM_FIELDS
from commera.option_kinds import designate_default_attributes


def execute():
	"""The field arrives with after_migrate, after the patches: it is made here so the presets are filled in once."""
	create_custom_fields({"Item Attribute": CUSTOM_FIELDS["Item Attribute"]})
	designate_default_attributes()
