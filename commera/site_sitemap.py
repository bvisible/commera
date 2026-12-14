# //// Neoffice — added file (no upstream equivalent): a shop beside a website keeps both in the search engines.
"""Commera's `/sitemap.xml` also lists the website's own pages, and the old shop's index, while that app
is still installed, lists Commera's."""

from urllib.parse import unquote, urlsplit

import frappe

from commera import old_addresses
from commera.storefront_access import is_storefront_published

SITE_SEGMENT = "site"


def get_site_links() -> list[dict]:
	"""What `/sitemap.xml` listed before Commera took it, without the addresses that now redirect."""
	# Frappe's router reads the request's path: there is nothing to list outside a request.
	if not getattr(frappe.local, "request", None):
		return []
	app = "builder" if "builder" in frappe.get_installed_apps() else "frappe"
	links = frappe.get_module(f"{app}.www.sitemap").get_context(frappe._dict())["links"]
	old = set(frappe.get_all(old_addresses.DOCTYPE, pluck="source", limit_page_length=0))
	return [link for link in links if old_addresses.normalize(unquote(urlsplit(link["loc"]).path)) not in old]


def index_entries() -> list[str]:
	"""`sitemap_index_entries` hook, read by the old shop's index: the sitemaps of Commera's pages."""
	from commera.www.sitemap_segment import SEGMENT_CONFIG, segment_page_count

	if not is_storefront_published():
		return []
	return [
		f"sitemap-{segment}-{page}.xml"
		for segment in SEGMENT_CONFIG
		for page in range(1, segment_page_count(segment) + 1)
	]
