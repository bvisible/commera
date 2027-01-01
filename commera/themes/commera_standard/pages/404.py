from frappe import _

from commera.discovery import seo  # //// Neoffice — storefront_access: see below
from commera.sdk import catalog
from commera.storefront import access as storefront_access


def get_context(context):
	# //// Neoffice — any address nobody has leads here, in a closed shop too: upstream named and priced four products to a
	# visitor who may see none of it (private, in maintenance, not open yet). No search there either.
	context.is_closed = storefront_access.is_storefront_hidden()
	context.new_arrivals = (
		[] if context.is_closed else catalog.list_products(sort="new_arrival", page_size=4)["products"]
	)
	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Page not found"))
	return context
