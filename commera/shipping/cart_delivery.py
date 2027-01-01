# //// Neoffice — added file (no upstream equivalent)
"""What the cart says of its delivery before an address is known: the lowest price its buyer can be asked."""

import frappe
from frappe.utils import flt

from commera.checkout.delivery import get_cart_context
from commera.neo_cart_charges import has_nothing_to_ship
from commera.shipping.audience import keep_offered
from commera.shipping.coverage import get_store_shipping_rule
from commera.shipping.free_delivery import NOTHING, get_delivery_country, get_offered_rules
from commera.shipping.pricing import (
	UNPRICEABLE,
	get_band_value,
	get_covering_band,
	get_enabled_services,
	get_rule_bands,
	get_shipping_rule,
	price_service,
)
from commera.shipping.providers import is_offline_provider
from commera.shipping.rates import get_open_rate_profiles
from commera.shipping.rule_price import build_rows, get_rule_amount


def describe_cart_delivery(doc, free_delivery: dict) -> dict:
	"""`free_delivery`, with `delivery_from`: 0 once it is free, None when only the checkout can tell.
	A cart of what no parcel carries has no delivery at all: the key is absent, and the pages read it so."""
	if has_nothing_to_ship(doc):
		return dict(NOTHING)
	return {**free_delivery, "delivery_from": get_lowest_price(doc, free_delivery)}


def get_lowest_price(doc, free_delivery: dict) -> float | None:
	promised = free_delivery["free_delivery_above"] is not None
	if promised and not free_delivery["free_delivery_shortfall"]:
		return 0
	prices = get_prices(doc)
	if not prices:
		return None
	# No rule says it is a pickup: beside a paid option, one at no cost is never called a free delivery.
	paid = [price for price in prices if price]
	if paid and len(paid) < len(prices) and not promised:
		return None
	return min(paid or prices)


def get_prices(doc) -> list[float] | None:
	"""What each option offered to this cart costs now; None when a carrier's live price could be lower."""
	services = [
		service
		for service in keep_offered(doc, get_enabled_services())
		if not service.get("custom_shipping_rule")
	]
	carriers = [service.get("provider") for service in services if service.get("provider")]
	if get_open_rate_profiles() or not all(is_offline_provider(carrier) for carrier in carriers):
		return None
	prices = [price for rule in get_offered_rules(doc) if (price := price_rule(rule, doc)) is not None]
	if services:
		cart = get_cart_context(doc)
		# A rule that lists countries prices nothing elsewhere, as at the checkout (pricing.quote_services).
		country = get_delivery_country(doc, doc.get("company"))
		store_rule = get_shipping_rule(get_store_shipping_rule(), country)
		bands, value = get_rule_bands(store_rule), get_band_value(store_rule, cart)
		for service in services:
			priced = price_service(service, None, cart, get_covering_band(bands.get(service["name"]), value))
			if priced is not UNPRICEABLE:
				prices.append(priced[0])
	return prices


def price_rule(rule, doc) -> float | None:
	"""What the checkout will ask for this rule, its VAT included; None when it does not take this cart."""
	shown = len(frappe.local.message_log)
	try:
		amount = get_rule_amount(rule, doc)
		return (
			None
			if amount is None
			else flt(sum(row["tax_amount"] for row in build_rows(rule, doc, amount)), 2)
		)
	except frappe.ValidationError:
		# The checkout logs it for the merchant (rule_price.py): a cart is read too often to do it here.
		del frappe.local.message_log[shown:]
		return None
