import frappe

from commera.merchant_feed_shop import serve  # //// Neoffice — the shop's own rules, prices and languages
from commera.storefront_access import is_storefront_hidden


def get_context(context):
	context.no_cache = 1
	if is_storefront_hidden():
		raise frappe.DoesNotExistError
	context.content = serve()  # //// Neoffice
