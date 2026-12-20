# //// Neoffice — added file (no upstream equivalent)
"""Commera Admin drafts a supplier order and a sales invoice. The dashboard prepares them as the shop's owner, who
holds no Purchase User or Accounts User. Create and write only: nothing is validated, cancelled or deleted. Granted
once; only the missing rights are set, and a migrate never grants them back."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache

from commera.patches.grant_commera_admin_translation_rights import grant_rights
from commera.roles import COMMERA_ADMIN

DRAFT_RIGHTS = ("read", "write", "create")
DOCTYPES = ("Purchase Order", "Sales Invoice")


def execute():
	# A site without the role gets these rights with it, from add_commera_roles.
	if not frappe.db.exists("Role", COMMERA_ADMIN):
		return
	for doctype in DOCTYPES:
		# Only a site where the buying and accounting modules are installed has them.
		if not frappe.db.exists("DocType", doctype):
			continue
		grant_rights(doctype, DRAFT_RIGHTS)
		clear_permissions_cache(doctype)
