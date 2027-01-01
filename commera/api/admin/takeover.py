# //// Neoffice — added file (no upstream equivalent)
"""The merchant's home takes over the webshop's shop (webshop_catalog/takeover.py)."""

import frappe

from commera.platform.roles import SHOP_OWNER_ROLES
from commera.shipping import collected
from commera.webshop_catalog import left_behind, migration, takeover


@frappe.whitelist(methods=["POST"])
def start_takeover(deliveries: dict | str | None = None):
	"""`deliveries`: how the buyers get their order with each free delivery, {rule: the place where they come, or nothing}."""
	frappe.only_for(SHOP_OWNER_ROLES)
	if takeover.read_awaited():
		migration.check_ready()
		if deliveries is not None:
			collected.keep_answers(frappe.parse_json(deliveries))
		takeover.start()
	return takeover.get_state()


@frappe.whitelist(methods=["GET"])
def get_free_deliveries():
	"""The deliveries of the former shop that cost nothing: the merchant says, before the takeover, whether the buyers come."""
	frappe.only_for(SHOP_OWNER_ROLES)
	return collected.get_questions() if takeover.read_awaited() else []


@frappe.whitelist(methods=["GET"])
def get_left_behind():
	"""What the takeover about to start will not bring over, or will leave off: asked when its window opens."""
	frappe.only_for(SHOP_OWNER_ROLES)
	return left_behind.get_foreseen_lines() if takeover.read_awaited() else []
