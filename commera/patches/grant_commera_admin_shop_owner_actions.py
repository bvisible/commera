# //// Neoffice — added file (no upstream equivalent)
"""Commera Admin runs the whole shop from its dashboard: the themes, the delivery options and the analytics settings.
The doctype JSON grants it; a site that holds Custom DocPerm rows ignores the JSON, so the rows are added here.
Shop Theme is read only: writing one over the API also builds a DocType and moves theme folders on the server."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache

from commera.patches.grant_commera_admin_translation_rights import grant_rights
from commera.platform.roles import COMMERA_ADMIN

SHOP_RIGHTS = {
	"Shop Theme": ("read",),
	"Shipping Service": ("read", "write", "create", "delete"),
	"Analytics Settings": ("read", "write"),
}


def execute():
	# A site without the role gets these rights with it, from the doctype JSON.
	if not frappe.db.exists("Role", COMMERA_ADMIN):
		return
	for doctype, rights in SHOP_RIGHTS.items():
		# Without Custom DocPerm rows, the doctype JSON grants these rights.
		if frappe.db.exists("Custom DocPerm", {"parent": doctype}):
			grant_rights(doctype, rights)
			clear_permissions_cache(doctype)
