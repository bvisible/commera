# //// Neoffice — added file (no upstream equivalent)
"""The shop's categories page."""

from frappe import _

from commera.discovery import seo
from commera.webshop_catalog import listing

# Kept a minute for visitors; its counts are kept longer (webshop_catalog/listing.py).
cacheable_ssr = True
ssr_query_params = frozenset()


def get_context(context):
	context.page = listing.get_categories_page()
	context.seo = seo.build_page_seo({}, display_name=_("Categories"))
	return context
