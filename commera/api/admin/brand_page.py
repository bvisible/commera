# //// Neoffice — added file (no upstream equivalent)
"""The logo, the text and the Google texts of a brand's page: the list of its products (webshop_catalog/listing.py). They live
on the ERP's Brand, which the shop's admin only reads: the check is made here, and nothing else of it is written."""

from urllib.parse import quote

import frappe
from frappe.utils import cstr

from commera.api.admin.category_page import get_changes, read_texts
from commera.platform.roles import SHOP_OWNER_ROLES
from commera.search.facets import get_filter_brands


@frappe.whitelist()
@frappe.read_only()
def get_brand_page(brand: str) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	return read_page(frappe.get_doc("Brand", cstr(brand)))


@frappe.whitelist(methods=["POST"])
def save_brand_page(
	brand: str,
	image: str | None = None,
	text: str | None = None,
	html: str | None = None,
	seo_title: str | None = None,
	seo_description: str | None = None,
) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	doc = frappe.get_doc("Brand", cstr(brand))
	if changes := get_changes(doc, image, text, html, seo_title, seo_description):
		doc.update(changes)
		doc.save(ignore_permissions=True)
	return read_page(doc)


def read_page(doc) -> dict:
	"""`address` is empty while the shop sells nothing of the brand: a visitor would open an empty list."""
	return {
		**read_texts(doc, doc.brand or doc.name),
		"has_slides": False,
		"handle": doc.name,
		"address": f"/products?brands={quote(doc.name, safe='')}" if doc.name in get_filter_brands() else "",
		"can_write": True,
	}
