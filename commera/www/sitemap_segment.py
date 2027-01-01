from urllib.parse import quote  # //// Neoffice — see get_context (brand pages)

import frappe
from frappe.utils.data import cint

from commera.discovery.sitemap import (
	DEFAULT_URLS_PER_SITEMAP,
	SEGMENT_CONFIG,
	URL_SAFE_CHARACTERS,
	add_localized,
	format_lastmod,
	get_docs_per_page,
	get_homepage_slots,
	get_segment_filters,
	get_urls_per_page,
	latest_lastmod,
	segment_page_count,
)
from commera.localization.urls import SiteLocales
from commera.site_sitemap import SITE_SEGMENT, get_site_links  # //// Neoffice
from commera.storefront.access import is_storefront_hidden  # //// Neoffice
from commera.webshop_catalog.listing import get_brand_sitemap_rows  # //// Neoffice

# //// Neoffice — the segment of the brand pages: no document of its own to page through.
BRAND_SEGMENT = "brands"

__all__ = [
	"BRAND_SEGMENT",  # //// Neoffice
	"DEFAULT_URLS_PER_SITEMAP",
	"SEGMENT_CONFIG",
	"URL_SAFE_CHARACTERS",
	"add_localized",
	"format_lastmod",
	"get_context",
	"get_docs_per_page",
	"get_homepage_slots",
	"get_segment_filters",
	"get_urls_per_page",
	"latest_lastmod",
	"segment_page_count",
]


def get_context(context):
	# Stay out of the page cache so freshly published routes appear promptly.
	context.no_cache = 1

	seg_type = frappe.form_dict.get("seg_type")
	page = cint(frappe.form_dict.get("page"))

	urls = []
	context.urls = urls

	# //// Neoffice — the website's own pages, listed whole: a site has a few hundred at most.
	if seg_type == SITE_SEGMENT and page == 1:
		urls.extend({**link, "changefreq": "weekly", "priority": "0.5"} for link in get_site_links())
		return

	# //// Neoffice — the brand pages, listed whole: a shop has a few hundred at most.
	if seg_type == BRAND_SEGMENT and page == 1 and not is_storefront_hidden():
		locales = SiteLocales.load()
		for row in get_brand_sitemap_rows():
			path = f"/products?brands={quote(row.name, safe='')}"
			add_localized(urls, path, format_lastmod(row.modified), "weekly", "0.5", locales)
		return

	config = SEGMENT_CONFIG.get(seg_type)
	if not config or page < 1 or is_storefront_hidden():  # //// Neoffice: nothing of a closed shop
		return

	locales = SiteLocales.load()
	docs_per_page = get_docs_per_page(locales)
	homepage = get_homepage_slots(config)
	start = (page - 1) * docs_per_page
	if start < homepage:
		add_localized(urls, "/", None, config["changefreq"], config["priority"], locales)

	# A page length of 0 means no limit.
	length = docs_per_page - max(homepage - start, 0)
	if length < 1:
		return
	route_field = config["route_field"]
	rows = frappe.get_all(
		config["doctype"],
		filters=get_segment_filters(config),
		fields=[route_field, "modified"],
		# The name breaks ties, so a bulk update cannot shuffle a route between pages.
		order_by="modified desc, name desc",
		limit_start=max(start - homepage, 0),
		limit_page_length=length,
	)
	for row in rows:
		route = row.get(route_field)
		add_localized(
			urls,
			config["build_path"](route),
			format_lastmod(row.modified),
			config["changefreq"],
			config["priority"],
			locales,
		)
