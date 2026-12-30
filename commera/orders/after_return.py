# //// Neoffice — added file (no upstream equivalent)
"""What became of the goods a buyer gave back, on the page of their order: the record of the ERP's returns window, where
the whole journey of the piece is, and what was asked of its supplier since. The ERP answers through its hook
`neo_after_a_return` (neoffice_theme `logistics/piece_trail.py`) with what this person may read; without it, nothing."""

import frappe

ICONS = {"Supplier Dispute": "lucide-split", "Supplier Return": "lucide-undo-2"}


def read_after(return_note: str) -> dict | None:
	"""{"record", "steps": [{"title", "facts", "doctype", "name", "at"}]}"""
	for path in frappe.get_hooks("neo_after_a_return"):
		try:
			told = frappe.get_attr(path)(return_note)
		except Exception:  # the page of the order opens all the same
			frappe.log_error("What became of a return could not be read", frappe.get_traceback())
			continue
		if told:
			return told
	return None


def name_records(notes: list[dict]) -> list[dict]:
	"""The return notes of the order's page, each with the record that « Returned » opens, when there is one."""
	for note in notes:
		told = read_after(note.name) if note.docstatus == 1 else None
		note.record = told["record"] if told else None
	return notes


def describe_events(order_name: str) -> list[dict]:
	"""What the order's activity says of the supplier."""
	if not frappe.get_hooks("neo_after_a_return"):
		return []
	back = {"against_sales_order": order_name, "docstatus": 1, "qty": ["<", 0]}
	notes = frappe.get_all("Delivery Note Item", back, pluck="parent", distinct=True)
	steps = [step for note in notes for step in (read_after(note) or {}).get("steps", [])]
	return [
		{
			"id": f"supplier:{position}:{step['name']}",  # one document may say two steps
			"at": step["at"],
			"text": step["title"],
			"icon": ICONS.get(step["doctype"], "lucide-circle-check"),
			"detail": " · ".join([step["name"], *step["facts"]]),
		}
		for position, step in enumerate(steps)
	]
