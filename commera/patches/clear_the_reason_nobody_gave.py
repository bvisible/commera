# //// Neoffice — added file (no upstream equivalent)
"""Upstream's field gave « Other » by default as the reason for a return, on every line of every delivery note. Taken out
where nobody chose it: everywhere, except on a return of a shop that offers « Other » to its buyers."""

import frappe

LINE, REASON, DEFAULT = "Delivery Note Item", "custom_reason_for_return", "Other"


def execute():
	if not frappe.db.has_column(LINE, REASON):
		return
	line = frappe.qb.DocType(LINE)
	clear = frappe.qb.update(line).set(line[REASON], None).where(line[REASON] == DEFAULT)
	if is_offered():
		note = frappe.qb.DocType("Delivery Note")
		clear = clear.where(
			line.parent.notin(frappe.qb.from_(note).select(note.name).where(note.is_return == 1))
		)
	clear.run()


def is_offered() -> bool:
	return bool(frappe.db.exists("Return Reason", {"parent": "Commera Settings", "display_name": DEFAULT}))
