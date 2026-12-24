# //// Neoffice — added file (no upstream equivalent)
"""Whether a doctype can be loaded as a document: its row exists and an app owns its module (R14)."""

import frappe


def is_doctype_loadable(doctype: str) -> bool:
	"""Its row exists, and the module it belongs to is mapped to an app of the bench (Frappe's own loading test)."""
	module = frappe.db.get_value("DocType", doctype, "module", cache=True)
	if not module:
		return False
	if frappe.local.module_app is None:
		frappe.setup_module_map()
	return frappe.scrub(module) in frappe.local.module_app
