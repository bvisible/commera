# //// Neoffice — added file (no upstream equivalent)
"""The Item form's one button towards the shop: put the item online, or go and see it there."""

import frappe

from commera.webshop_catalog import put_online


@frappe.whitelist(methods=["POST"])
def put_item_online(item_code: str, sites: str | list | None = None) -> dict:
	# A form sends nothing as an empty text.
	return put_online.put_item_online(item_code, sites=frappe.parse_json(sites) if sites else None)


@frappe.whitelist()
def get_sites_to_choose() -> list:
	frappe.has_permission("Website Item", "read", throw=True)
	return put_online.get_sites_to_choose()


@frappe.whitelist()
def get_shop_place(item_code: str) -> dict:
	frappe.has_permission("Item", "read", doc=item_code, throw=True)
	return put_online.get_shop_place(item_code)
