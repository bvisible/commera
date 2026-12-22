# //// Neoffice — added file (no upstream equivalent): what the Google Merchant Center feed sends and leaves out.
from contextlib import nullcontext

import frappe
from frappe import _

from commera import merchant_feed_languages as languages
from commera import merchant_feed_rules as rules
from commera.merchant_feed import MerchantFeed
from commera.roles import is_commera_admin


@frappe.whitelist()
def get_feed_report(language: str | None = None) -> dict:
	"""The address to give Google, whether it answers, and what the feed sent and left out by reason. `language` is one
	of `languages`, the website profile's: its feed holds only what is translated, and `missing` says what is not yet."""
	if not is_commera_admin():
		frappe.throw(_("Not permitted"), frappe.PermissionError)
	spoken = languages.get_languages()
	if language and language not in spoken:
		raise frappe.DoesNotExistError
	with languages.speaking(language) if language else nullcontext():
		feed = MerchantFeed()
		feed.get_xml()
		missing = {"missing": languages.get_missing(language, feed.report)} if language else {}
	return {
		"address": rules.get_address(language),
		"on": rules.get_settings()["on"],
		"second_hand": rules.sends_second_hand(),
		"languages": spoken,
		**feed.report,
		**missing,
	}
