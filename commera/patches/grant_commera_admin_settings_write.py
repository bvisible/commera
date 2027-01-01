# //// Neoffice — added file (no upstream equivalent)
"""Commera Admin writes Commera Settings: the dashboard saves the shop's settings as the shop's owner, who holds
no Website Manager. Granted once; only the missing right is set, and a migrate never grants it back."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache

from commera.patches.grant_commera_admin_translation_rights import grant_rights
from commera.platform.roles import COMMERA_ADMIN

DOCTYPE = "Commera Settings"


def execute():
	# A site without the role gets these rights with it, from add_commera_roles.
	if not frappe.db.exists("Role", COMMERA_ADMIN):
		return
	grant_rights(DOCTYPE, ("read", "write"))
	clear_permissions_cache(DOCTYPE)
