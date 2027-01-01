from frappe import _

from commera.discovery.seo import apply_title_template, default_seo
from commera.localization import street  # //// Neoffice — the Swiss address form (street.py)
from commera.localization.address_countries import AddressCountries, get_market_switches
from commera.sdk import shop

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
	# //// Neoffice — no `country_titles`: an address comes with its `lines`, country translated (street.py).
	return context
