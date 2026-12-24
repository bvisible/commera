# //// Neoffice — added file (no upstream equivalent)
"""A Shipping Rule named by our delivery options, which are read from a list kept an hour and may name a deleted one."""

import frappe


def find_rule(name: str):
	"""The Shipping Rule, or None when it is gone: no error, no word of it to the buyer, and their other messages kept."""
	shown = len(frappe.local.message_log)
	try:
		return frappe.get_cached_doc("Shipping Rule", name)
	except frappe.DoesNotExistError:
		del frappe.local.message_log[shown:]
		return None
