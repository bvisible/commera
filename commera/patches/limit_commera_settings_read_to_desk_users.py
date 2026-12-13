# //// Neoffice — added file (no upstream equivalent)
"""Commera Settings was readable by the role All, portal customers included: swap that row for Desk User.
A site with Custom DocPerm copies of the doctype JSON keeps the old row, so only an unchanged one is swapped."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache

DOCTYPE = "Commera Settings"
STAFF_ROLE = "Desk User"
# A row that grants one of these was widened by a merchant: the doctype JSON gave All only "read" (print,
# email, report, export and share are on by default in every permission row).
WIDENED_RIGHTS = ("write", "create", "delete", "submit", "cancel", "amend", "import")


def execute():
	row = frappe.db.get_value(
		"Custom DocPerm",
		{"parent": DOCTYPE, "role": "All", "permlevel": 0},
		["name", "if_owner", *WIDENED_RIGHTS],
		as_dict=True,
	)
	if not row or row.if_owner or any(row[right] for right in WIDENED_RIGHTS):
		return

	if frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": STAFF_ROLE, "permlevel": 0}):
		frappe.delete_doc("Custom DocPerm", row.name, force=True, ignore_permissions=True)
	else:
		frappe.db.set_value("Custom DocPerm", row.name, "role", STAFF_ROLE)
	clear_permissions_cache(DOCTYPE)
