from frappe.utils import get_url

from commera.site_sitemap import SITE_SEGMENT, get_site_links  # //// Neoffice
from commera.storefront_access import is_storefront_hidden  # //// Neoffice
from commera.www.sitemap_segment import (
	SEGMENT_CONFIG,
	latest_lastmod,
	segment_page_count,
)


def get_context(context):
	# Index of paginated child sitemaps — the catalogue exceeds the 50k-URL cap of a single file.
	sitemaps = []
	# //// Neoffice — a closed shop lists nothing of its catalogue; the website keeps its own pages.
	for seg_type in [] if is_storefront_hidden() else SEGMENT_CONFIG:
		lastmod = latest_lastmod(seg_type)
		for page in range(1, segment_page_count(seg_type) + 1):
			sitemaps.append(
				{
					"loc": get_url(f"/sitemap-{seg_type}-{page}.xml"),
					"lastmod": lastmod,
				}
			)

	# //// Neoffice — the website's own pages stay in the sitemap the shop answers (site_sitemap.py).
	if get_site_links():
		sitemaps.append({"loc": get_url(f"/sitemap-{SITE_SEGMENT}-1.xml"), "lastmod": None})

	context.sitemaps = sitemaps
	context.no_cache = 1
