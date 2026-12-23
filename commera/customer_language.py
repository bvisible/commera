# //// Neoffice — added file (no upstream equivalent): a customer who orders from a page speaks that page's language.
"""The old shop wrote the language of the page an order came from on a customer who had none: the print language of
their invoices and mails. A request that says nothing (a payment callback, a job, the desk) writes nothing."""

import frappe

from commera import shop
from commera.localization import theme_content
from commera.localization.languages import StorefrontLanguages
from commera.localization.resolver import find_request_language, get_localization, get_localized_request


def get_request_language() -> str | None:
	"""What the request itself asked in: its page's language (the shop's own with no prefix), or a call's `_lang`."""
	if code := theme_content.get_language():  # a language of the website profile, which Commera does not list
		return code
	if localized := get_localized_request():
		return localized.localization.language.code
	code = frappe.form_dict.get("_lang")
	if not isinstance(code, str):
		return None
	# A call has no prefix: the theme sees no language in its address, only the page's `_lang` says it.
	if theme_content.is_profile_language(code):
		return code
	language = find_request_language(code)
	return language.code if language else None


def get_usable_language() -> str | None:
	"""The request's language, when the site has it as a Language to print in."""
	code = get_request_language()
	return code if code and frappe.db.exists("Language", code) else None


def get_page_prefix(code: str | None, stamp: str | None) -> str:
	"""What the link of an e-mail opens a page under, to be read in `code`: a language of the shop, or one the website
	profile of the shop of `stamp` adds; the shop's own when it is no longer offered."""
	languages = StorefrontLanguages.load()
	if language := languages.find(code):
		return f"/{language.code.lower()}"
	profile = shop.get_shop_of(stamp) or shop.get_default_name()
	filters = {"parenttype": "Website Profile", "parent": profile, "language": code, "enabled": 1}
	if code and profile and frappe.db.exists("Site Language", filters):
		return f"/{code}"
	return f"/{languages.default.code.lower()}"


def get_document_language() -> str:
	"""What a cart's quotation prints in: the language of the page, which the website profile may add to the shop's own."""
	code = get_usable_language()
	return code if code and theme_content.is_profile_language(code) else get_localization().language.code


def stamp(customer) -> None:
	"""A customer about to be made speaks the language of the page they come from. The one a new document already
	carries is the site's default, not theirs: it only stays when the request says nothing."""
	if customer.meta.has_field("language") and (code := get_usable_language()):
		customer.language = code


def fill(quotation) -> None:
	"""The customer of a cart who has none gets the language of the page they order from; never overwritten."""
	name = quotation.get("party_name") if quotation.get("quotation_to") == "Customer" else None
	if not name or not frappe.get_meta("Customer").has_field("language"):
		return
	if not frappe.db.get_value("Customer", name, "language") and (code := get_usable_language()):
		frappe.db.set_value("Customer", name, "language", code, update_modified=False)
