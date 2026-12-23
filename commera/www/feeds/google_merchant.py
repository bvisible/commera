import frappe

from commera import guest_gates, merchant_feed_rules  # //// Neoffice — see get_context
from commera.merchant_feed import MerchantFeed
from commera.storefront_access import is_storefront_hidden


def get_context(context):
	context.no_cache = 1
	# //// Neoffice — a feed is priced, public and cached for everyone: a merchant who hides his prices from visitors
	# //// has no feed to give (guest_gates.py).
	if is_storefront_hidden() or guest_gates.hides_public_prices():
		raise frappe.DoesNotExistError
	# //// Neoffice — the old shop's settings keep their say: the feed switched off, or asked for with its token
	if not merchant_feed_rules.is_served(frappe.form_dict.get("token")):
		raise frappe.DoesNotExistError
	context.content = MerchantFeed().get_xml()
	merchant_feed_rules.note_reading(frappe.get_request_header("User-Agent"))  # //// Neoffice
