# //// Neoffice — added file (no upstream equivalent)
import frappe

from commera.orders.return_requests import add_first_reasons


def execute():
	"""A shop taken over kept its return delay, and its buyers read no reason to pick from."""
	settings = frappe.get_doc("Commera Settings")
	if not add_first_reasons(settings):
		return
	for row in settings.reason_for_return:
		row.db_insert()
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
