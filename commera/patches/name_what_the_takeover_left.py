# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over before Home named what stayed behind is told it too: read again, as before a takeover."""

import frappe

from commera.webshop_catalog import left_behind, migration, takeover


def execute():
	if takeover.FIRST_STEP not in migration.get_journal() or left_behind.read_kept():
		return
	try:
		report = left_behind.foresee()
		report["payments"].pop("kept", None)  # a method that is on by now is no news of the takeover
		left_behind.keep(report)
	except Exception:
		# A list to read is not worth a migration that stops.
		frappe.log_error("What the takeover left behind could not be named", frappe.get_traceback())
