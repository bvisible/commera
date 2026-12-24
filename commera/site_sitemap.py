# //// Neoffice — added file (no upstream equivalent): a shop beside a website keeps both in the search engines.
"""Commera's `/sitemap.xml` also lists the website's own pages, and the old shop's index, while that app
is still installed, lists Commera's."""

from urllib.parse import unquote, urlsplit

import frappe

from commera import old_addresses
from commera.storefront_access import is_storefront_hidden, is_storefront_path, is_storefront_published
from commera.webshop_catalog import takeover

SITE_SEGMENT = "site"


def get_site_links() -> list[dict]:
	"""What `/sitemap.xml` listed before Commera took it, without the addresses this visitor cannot open."""
	# Frappe's router reads the request's path: there is nothing to list outside a request.
	if not getattr(frappe.local, "request", None):
		return []
	app = "builder" if "builder" in frappe.get_installed_apps() else "frappe"
	links = frappe.get_module(f"{app}.www.sitemap").get_context(frappe._dict())["links"]
	dead = set()
	if not takeover.is_serving():
		dead = set(frappe.get_all(old_addresses.DOCTYPE, pluck="source", limit_page_length=0))
	dead |= get_other_site_routes()
	hidden = is_storefront_hidden()
	kept = []
	for link in links:
		path = old_addresses.normalize(unquote(urlsplit(link["loc"]).path))
		if path not in dead and not (hidden and is_storefront_path(path)):
			kept.append(link)
	return kept


def get_other_site_routes() -> set[str]:
	"""Builder lists the pages of every site of an instance; only this site's answer here."""
	profile = getattr(frappe.local, "website_profile", None)
	if not profile or not frappe.db.has_column("Builder Page", "neo_website_profile"):
		return set()
	pages = frappe.get_all(
		"Builder Page",
		filters={"published": 1},
		fields=["route", "neo_website_profile"],
		limit_page_length=0,
	)
	return get_foreign_routes(pages, profile)


def get_foreign_routes(pages: list[dict], profile: str) -> set[str]:
	"""Routes only another site serves: a page without a site, or of this one, keeps its route."""
	served = {page.route for page in pages if page.neo_website_profile in (None, "", profile)}
	return {(page.route or "").strip("/") for page in pages if page.route not in served}


def get_other_apps_entries() -> list[str]:
	"""The sitemaps the other apps keep for this site, by the same `sitemap_index_entries` hook: the old shop's index read
	it, and the job openings have no other way into the index. An app that fails takes nothing away from the others."""
	entries = []
	for method in frappe.get_hooks("sitemap_index_entries"):
		if method == "commera.site_sitemap.index_entries":
			continue  # the index lists its own pages itself
		try:
			entries += frappe.get_attr(method)() or []
		except Exception:
			frappe.log_error(f"Sitemap: {method} failed")
	return [entry.lstrip("/") for entry in dict.fromkeys(entries)]


def index_entries() -> list[str]:
	"""`sitemap_index_entries` hook, read by the old shop's index: the sitemaps of Commera's pages."""
	from commera.webshop_catalog.listing import get_brand_sitemap_rows
	from commera.www.sitemap_segment import BRAND_SEGMENT, SEGMENT_CONFIG, segment_page_count

	if not is_storefront_published() or is_storefront_hidden():
		return []
	entries = [
		f"sitemap-{segment}-{page}.xml"
		for segment in SEGMENT_CONFIG
		for page in range(1, segment_page_count(segment) + 1)
	]
	if get_brand_sitemap_rows():
		entries.append(f"sitemap-{BRAND_SEGMENT}-1.xml")
	return entries
