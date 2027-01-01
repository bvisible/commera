# //// Neoffice — imports of our page: the key of the link, the shop's contact, the way to sign in
from urllib.parse import urlencode

import frappe
from frappe import _

from commera import shop_contact
from commera.b2b import quote_access, quote_settings
from commera.b2b.neo_quotes import get_shop_title  # //// Neoffice
from commera.b2b.quotes import (
	format_quote_detail,
	get_quote_address_countries,
	load_buyer_quote,
)
from commera.checkout.prices import get_document_market

# //// Neoffice — upstream: seo, and the quotes module alone
from commera.discovery import seo
from commera.localization import street  # //// Neoffice
from commera.localization.address_countries import AddressCountries
from commera.sdk.format import url  # //// Neoffice
from commera.sdk.shop import get_country_options

# //// Neoffice — the page opens by a private link too: no proxy keeps it, no search engine lists it.
no_cache = True


# //// Neoffice — upstream's page is the signed-in wholesale buyer's. Any buyer has a quote now, and opens it with the
# //// key of its e-mail (`key`, b2b/quote_access.py): the page then stands without the account around it.
def get_context(context):
	quote_name = (frappe.form_dict.get("id") or "").strip()
	key = frappe.form_dict.get("key") or None
	is_visitor = frappe.session.user == "Guest"
	context.no_cache = 1
	context.title = _("Quote")
	context.quote = None
	context.quote_error = ""
	context.quote_key = (
		key or ""
	)  # //// Neoffice — the page's own calls carry it; no tracker reads the address with it
	# //// Neoffice — the page stands without the account for whoever opens it by the link
	context.login_url = None
	context.in_account = not is_visitor
	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Quote"))
	if not quote_name:
		context.quote_error = _("Quote not found.")
		return
	try:
		# //// Neoffice — `key`: the link of the e-mail
		quotation, _customer = load_buyer_quote(quote_name, key=key)
		detail = format_quote_detail(quotation, for_buyer=True)
		# //// Neoffice — an address may be asked for once the quote is accepted, on the page as it stands.
		if detail["can_pay"]:
			countries = AddressCountries.of(get_document_market(quotation))
			options = get_quote_address_countries(quotation)
			context.countries = get_country_options(options)
			default = countries.default_country()
			context.default_country = default if any(row["name"] == default for row in options) else ""
		context.quote = detail
		context.title = _("Quote {0}").format(detail["display_id"])
		describe_page(context, quotation, key)  # //// Neoffice
	except frappe.PermissionError:
		context.quote_error = _("You don't have access to this quote.")
		# //// Neoffice — without the key of its e-mail, a buyer with an account signs in to read it.
		if is_visitor:
			context.quote_error = _("Open it by the link of your email, or sign in.")
			context.login_url = get_login_url(quote_name)
	except frappe.DoesNotExistError:
		context.quote_error = _("Quote not found.")


# //// Neoffice — added functions (no upstream equivalent)
def describe_page(context, quotation, key: str | None) -> None:
	context.in_account = context.in_account and quotation.flags.quote_access != quote_access.LINK
	context.quote_answer = quote_settings.get_announced_answer()
	context.shop_name = get_shop_title(quotation)
	context.contact = shop_contact.get_contact()
	context.swiss = street.get_form_config()
	asked = {"quote_name": quotation.name, **({"key": key} if key else {})}
	context.pdf_url = f"/api/v2/method/commera.api.storefront.quotes.download_quote?{urlencode(asked)}"


def get_login_url(quote_name: str) -> str:
	page = f"{url('/account/quotes/detail')}?{urlencode({'id': quote_name})}"
	return f"{url('/account/login')}?{urlencode({'redirect-to': page})}"
