import frappe
from frappe import _

from commera.automation import follow_ups  # //// Neoffice — the emails after an order
from commera.commera_b2b.audience import may_pay_in_store  # //// Neoffice — an order collected in store
from commera.commera_swiss_payments import actions  # //// Neoffice — PayPal's button
from commera.customers.addresses import get_country_list
from commera.discovery import seo
from commera.localization import street  # //// Neoffice — the Swiss address form (street.py)
from commera.localization.address_countries import AddressCountries, get_market_switches
from commera.localization.address_states import get_address_format, get_phone_countries
from commera.referral_links import apply_link_code  # //// Neoffice — a link that carries a discount code
from commera.sdk import account, checkout, shop
from commera.sdk.cart import get_open_cart_quotation  # //// Neoffice
from commera.sdk.format import url
from commera.shipping.collected import only_collects  # //// Neoffice
from commera.taxes.service import get_store_tax_context
from commera.www.cart.checkout import get_checkout_prefill

no_cache = True

PREFILL_FIELD_MAP = {
	"email": "email",
	"first_name": "first_name",
	"last_name": "last_name",
	"full_address": "address_line1",
	"landmark": "address_line2",
	"city": "city",
	"state": "state",
	"country": "country",
	"po_box": "pincode",
}


def get_starter_checkout_prefill() -> dict:
	country_rows = AddressCountries.current().within(get_country_list())
	raw = get_checkout_prefill(country_rows)
	return {PREFILL_FIELD_MAP[field]: value for field, value in raw.items() if field in PREFILL_FIELD_MAP}


# //// Neoffice — the checkout starts on the shopper's preferred addresses.
def get_preferred_addresses(addresses):
	preferred = {"shipping": None, "billing": None}
	for address in addresses:
		if address.get("is_shipping_address"):
			preferred["shipping"] = preferred["shipping"] or address["name"]
		if address.get("is_primary_address"):
			preferred["billing"] = preferred["billing"] or address["name"]
	return preferred


# //// Neoffice — who comes for an order collected in store: the person signed in, until they type somebody else.
def get_collector_prefill(is_guest: bool, prefill: dict) -> dict:
	known = prefill if is_guest else account.get_profile()
	return {field: known.get(field) or "" for field in ("first_name", "last_name", "phone")}


def get_context(context):
	apply_link_code()  # //// Neoffice — before the page reads the cart
	is_guest = frappe.session.user == "Guest"
	context.countries = shop.list_countries()
	context.other_markets = shop.list_other_market_countries()
	context.saved_addresses = [] if is_guest else account.list_addresses()
	context.pickup_locations = checkout.list_pickup_locations()
	# //// Neoffice — said where the place is chosen, before the payment
	context.pays_in_store = bool(context.pickup_locations) and may_pay_in_store(get_open_cart_quotation())
	context.tax = get_store_tax_context()
	# //// Neoffice — upstream's `country_titles` is gone: an address comes with its `lines`, country translated
	# (localization/street.py), and no page puts its parts together any more.
	context.checkout_config = {
		"is_guest": is_guest,
		"email": None if is_guest else account.get_profile()["email"],
		"country": AddressCountries.current().default_country(),
		"default_address_format": get_address_format(None),
		"phone_countries": get_phone_countries(),
		# //// Neoffice — what a Swiss address form needs (street.py).
		"swiss": street.get_form_config(),
		"saved_addresses": [address["name"] for address in context.saved_addresses],
		"preferred": get_preferred_addresses(context.saved_addresses),  # //// Neoffice — see above
		"saved_countries": {address["name"]: address["country"] for address in context.saved_addresses},
		"market_switches": get_market_switches(context.other_markets),
		"pickup_titles": {location["id"]: location["title"] for location in context.pickup_locations},
		"prefill": get_starter_checkout_prefill(),
		"provider_buttons": actions.get_provider_buttons(),  # //// Neoffice — the methods paid by their own button
		"provider_fields": actions.get_provider_fields(),  # //// Neoffice — the methods whose card is typed in the page
		# //// Neoffice — the shop writes to its buyers after the order: the page says it, and that they may refuse
		"follow_up_notice": follow_ups.are_on(),
		# //// Neoffice — no delivery is offered any more: the order is collected, and nothing else is proposed
		"collects_only": bool(context.pickup_locations) and only_collects(),
		"sign_in_url": f"{url('/account/login')}?redirect-to={url('/cart/checkout')}",
	}
	context.checkout_config["collector"] = get_collector_prefill(
		is_guest, context.checkout_config["prefill"]
	)  # //// Neoffice
	context.seo = seo.build_page_seo(
		{"noindex": 1}, display_name=_("Checkout", context="Storefront checkout")
	)
	return context
