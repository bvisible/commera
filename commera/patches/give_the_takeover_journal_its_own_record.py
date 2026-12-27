# //// Neoffice — added file (no upstream equivalent)
"""The journal of the takeover leaves Commera Settings for a record of its own. In the settings it changed their date at each
product saved, and a merchant who saved them meanwhile was refused. The former field goes once the copy has been read back."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import delete_custom_fields

from commera.webshop_catalog import migration

SETTINGS = "Commera Settings"
FORMER_FIELD = "custom_webshop_migration_journal"


def execute():
	# Before the types are migrated: the patches that follow read the journal, and would start another one.
	frappe.reload_doc("commera_ecommerce", "doctype", "commera_takeover_journal")
	if former := frappe.db.get_singles_dict(SETTINGS).get(FORMER_FIELD):
		former = frappe.parse_json(former)
		if not migration.get_journal():
			migration.save_journal(former)
		if migration.get_journal() != former:
			frappe.log_error(
				"The journal of the takeover is in two places",
				f"{SETTINGS}.{FORMER_FIELD} and {migration.JOURNAL} differ: both are kept, the second one is read.",
			)
			return
	delete_custom_fields({SETTINGS: [{"fieldname": FORMER_FIELD}]})
	frappe.db.delete("Property Setter", {"doc_type": SETTINGS, "field_name": FORMER_FIELD})
	frappe.db.delete("Singles", {"doctype": SETTINGS, "field": FORMER_FIELD})
	frappe.clear_cache(doctype=SETTINGS)
