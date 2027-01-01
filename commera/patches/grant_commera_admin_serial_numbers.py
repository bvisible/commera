# //// Neoffice — added file (no upstream equivalent)
"""A used unit comes into the stock with its serial number: ERPNext writes the bundle that holds the number as the
shop's owner. Granted once, only the missing rights are set, and a migrate never grants them back."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache

from commera.patches.grant_commera_admin_translation_rights import grant_rights
from commera.platform.roles import ADMIN_PERMISSIONS, COMMERA_ADMIN

BUNDLE = "Serial and Batch Bundle"


def execute():
	# A site without the role gets the rights with it, from add_commera_roles.
	if not frappe.db.exists("Role", COMMERA_ADMIN):
		return
	grant_rights(BUNDLE, ADMIN_PERMISSIONS[BUNDLE])
	clear_permissions_cache(BUNDLE)
