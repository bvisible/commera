"""Drop the Custom DocPerm rows Commera made for its own doctypes, now that their JSON grants Commera
Admin. Only an exact copy of the doctype's DocPerm is dropped, so a merchant's changes stay."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache
from frappe.permissions import reset_perms, rights

# The Commera doctypes that roles.ADMIN_PERMISSIONS listed before this patch.
COMMERA_DOCTYPES = (
	"Style Attribute Variant",
	"Commera Discount",
	"Product Review",
	"Shop Web Page",
	"Commera Collection",
	"Shop Theme Settings",
	# Not "Commera Settings": its JSON "All" row trips Semgrep's relaxed-permissions rule on edit.
	"Commera Webhook",
	"Theme Layout",
	# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's "Content Translation" collides with another app's on a site (b3e6b363).
	"Commera Content Translation",
)
RULE_FIELDS = ("role", "permlevel", "if_owner", "mask", *rights)


def execute():
	for doctype in COMMERA_DOCTYPES:
		if not frappe.db.exists("Custom DocPerm", {"parent": doctype}):
			continue
		if get_rules("Custom DocPerm", doctype) != get_rules("DocPerm", doctype):
			print(f"{doctype}: kept its Custom DocPerm rows, which differ from the doctype's own")
			continue
		reset_perms(doctype)
		clear_permissions_cache(doctype)


def get_rules(permission_doctype: str, doctype: str) -> list[tuple]:
	# //// Neoffice — Frappe 15 has no `mask` column on DocPerm: compare only the columns the site has.
	# Frappe 16 has them all, so nothing changes there. To remove when the fleet runs Frappe 16.
	fields = [field for field in RULE_FIELDS if frappe.db.has_column(permission_doctype, field)]
	rows = frappe.get_all(permission_doctype, filters={"parent": doctype}, fields=fields)
	return sorted(tuple(row[field] or 0 for field in fields) for row in rows)
