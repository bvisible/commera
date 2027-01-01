# //// Neoffice — added file (no upstream equivalent): « Be found on Google », the card of Home and its window.
import frappe

from commera.catalog import google_readiness
from commera.platform.roles import SHOP_OWNER_ROLES


@frappe.whitelist(methods=["GET"])
def get_google_readiness(point: str | None = None) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	return google_readiness.get_readiness(point)
