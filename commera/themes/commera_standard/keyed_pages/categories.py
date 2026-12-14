# //// Neoffice — added file (no upstream equivalent)
"""The shop's categories page, served only while `commera_categories_page` is on."""

from frappe import _

from commera import seo
from commera.webshop_catalog import listing

# One count per category: kept a minute for visitors, and dropped when the catalogue, a setting or the theme
# changes.
cacheable_ssr = True
ssr_query_params = frozenset()


def get_context(context):
	context.page = listing.get_categories_page()
	context.seo = seo.build_page_seo({}, display_name=_("Categories"))
	return context
