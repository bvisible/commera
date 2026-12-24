# //// Neoffice — added file (no upstream equivalent)
"""The merchant's home takes over the webshop's shop (webshop_catalog/takeover.py)."""

import frappe

from commera.roles import SHOP_OWNER_ROLES
from commera.webshop_catalog import migration, takeover


@frappe.whitelist(methods=["POST"])
def start_takeover():
	frappe.only_for(SHOP_OWNER_ROLES)
	if takeover.read_awaited():
		migration.check_ready()
		takeover.start()
	return takeover.get_state()
