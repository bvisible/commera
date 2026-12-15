# //// Neoffice — added file (no upstream equivalent): the old shop's `/sitemap_brands.xml`, answered by Commera while
# //// that app is installed, so that it lists what answers 200 (listed_addresses.py). Delete with the old shop.
from commera.listed_addresses import get_sitemap_links

no_cache = 1
base_template_path = "www/sitemap_brands.xml"


def get_context(context):
	return {"links": get_sitemap_links("brands")}
