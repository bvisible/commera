# //// Neoffice — added file (no upstream equivalent): what the search engines are told, for Settings → Analytics & pixels.
import frappe
from frappe.utils import cint, get_url

from commera import indexnow, indexnow_sending, shop_catalogue
from commera.api.admin.google_feed import check_admin
from commera.commera_b2b.partner_api.catalogue import in_shop


@frappe.whitelist(methods=["GET"])
def get_search_engines() -> dict:
	"""Whether engines are told of a change, and the address of each shop's sitemap; `shop` names it when there are several."""
	check_admin()
	shops = [row for row in shop_catalogue.get_shops() if row.online or row.is_default]
	return {
		"on": indexnow.get_settings()["on"],
		"sitemaps": [
			{"shop": row.title if len(shops) > 1 else "", "address": get_sitemap(row.name)} for row in shops
		]
		or [{"shop": "", "address": get_sitemap(None)}],
	}


def get_sitemap(shop: str | None) -> str:
	with in_shop(shop):
		return f"{indexnow_sending.get_public_base() or get_url().rstrip('/')}/sitemap.xml"


@frappe.whitelist(methods=["POST"])
def save_search_engines(on: int | str) -> dict:
	check_admin()
	indexnow.switch(bool(cint(on)))
	return get_search_engines()
