# //// Neoffice — `frappe` and `account` are read by get_country_titles, below.
import frappe
from frappe import _

from commera.localization import street  # //// Neoffice — the Swiss address form (street.py)
from commera.localization.address_countries import AddressCountries, get_market_switches
from commera.sdk import account, shop
from commera.seo import apply_title_template, default_seo

no_cache = True


def get_context(context):
	context.seo = {**default_seo(), "title": apply_title_template(_("Addresses")), "noindex": True}
	context.countries = shop.list_countries()
	context.other_markets = shop.list_other_market_countries()
	context.market_switches = get_market_switches(context.other_markets)
	context.default_country = AddressCountries.current().market_default_country()
	# //// Neoffice — the Swiss address form (street.py) starts on the shop's country, so its GeoAdmin suggestions
	# work without picking the country first.
	context.swiss = street.get_form_config()
	context.default_country = AddressCountries.current().default_country()
	# //// Neoffice — a saved address holds the country's record name, in English: the cards read its translated name.
	context.country_titles = get_country_titles(context.countries, context.other_markets)
	return context


# //// Neoffice — added: see country_titles above.
def get_country_titles(countries: list, other_markets: list) -> dict[str, str]:
	offered = [*countries, *(country for market in other_markets for country in market["countries"])]
	titles = {country["name"]: country["title"] for country in offered}
	saved = [] if frappe.session.user == "Guest" else account.list_addresses()
	# //// Neoffice — the names go through a variable: a subscript inside _() is taken for a text to translate.
	names = {address["country"] for address in saved if address["country"]}
	return titles | {name: _(name) for name in names}
