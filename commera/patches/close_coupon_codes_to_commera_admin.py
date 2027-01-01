# //// Neoffice — added file (no upstream equivalent)
"""Commera Admin no longer reads or writes Coupon Code: a code of the shop and a gift card are both one, and the standard
API gave the role the codes, their uses and their balance. The shop's screens write them, each with its own check. Where
the rows left copy the doctype's own rules, the doctype goes back to them, as drop_all_read_from_commera_settings does."""

import frappe
from frappe.core.doctype.doctype.doctype import clear_permissions_cache
from frappe.permissions import reset_perms

from commera.patches.drop_commera_custom_docperms import get_rules
from commera.platform.roles import COMMERA_ADMIN

DOCTYPE = "Coupon Code"


def execute():
	if not frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE, "role": ["!=", COMMERA_ADMIN]}):
		# Its row alone kept the doctype's own rules off: without one, the roles somebody took away would be back.
		frappe.db.set_value("Custom DocPerm", {"parent": DOCTYPE}, "role", "System Manager")
	frappe.db.delete("Custom DocPerm", {"parent": DOCTYPE, "role": COMMERA_ADMIN})
	if frappe.db.exists("Custom DocPerm", {"parent": DOCTYPE}) and get_rules(
		"Custom DocPerm", DOCTYPE
	) == get_rules("DocPerm", DOCTYPE):
		reset_perms(DOCTYPE)
	clear_permissions_cache(DOCTYPE)
