# //// Neoffice — added file (no upstream equivalent)
"""Commera Admin deletes the draft supplier order and the draft sales invoice Nora made for him: the "Undo" of her card
throws the draft away. A validated document cannot be deleted (it must be cancelled first, which he cannot), so this
reaches drafts only. Granted once; only the missing right is set, and a migrate never grants it back."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache

from commera.patches.grant_commera_admin_translation_rights import grant_rights
from commera.platform.roles import COMMERA_ADMIN

DOCTYPES = ("Purchase Order", "Sales Invoice")


def execute():
	# A site without the role gets the right with it, from add_commera_roles.
	if not frappe.db.exists("Role", COMMERA_ADMIN):
		return
	for doctype in DOCTYPES:
		# Only a site where the buying and accounting modules are installed has them.
		if not frappe.db.exists("DocType", doctype):
			continue
		grant_rights(doctype, ("delete",))
		clear_permissions_cache(doctype)
