# //// Neoffice — added file (no upstream equivalent). The account behind each payment method: upstream's methods hold
# //// their keys in their own settings, the Swiss ones have theirs in the payments app, where it can be missing.
"""Which methods can be paid with, and what the merchant reads of one that cannot. Upstream's list and card ask it."""

import frappe
from frappe import _

STRIPE_SETTINGS = "Stripe Gateway Settings"


def get_filters(connectors: list[str]) -> dict:
	"""A profile left switched on whose connector is not registered can charge nothing: not offered. No connector at all
	means the hook list cannot be read (a plugin's stand-in replaced it): nothing to filter by."""
	filters = {"enabled": 1}
	if connectors:
		filters["gateway_settings"] = ["in", connectors]
	return filters


def list_ready(gateways: list[str]) -> list[str]:
	"""Without the methods left on whose account was removed since, or is in doubt (a second TWINT account): the buyer
	chose one and read that the payment could not be started."""
	from commera.commera_payment_gateways import connectors

	if connectors.registry.get_provider_overrides(connectors.KIND) is not None:
		return gateways
	return [gateway for gateway in gateways if is_ready(get_settings(gateway))]


def is_ready(settings) -> bool:
	"""With its account, or its keys: Stripe left on at the first letters of a key refused every buyer who chose it."""
	from commera.commera_payment_gateways import neoffice_stripe

	if settings.doctype == STRIPE_SETTINGS:
		return neoffice_stripe.has_keys(settings)
	return not find_missing(settings)


def read_missing(settings, missing: list[str]) -> list[str]:
	"""The fields still to be filled in, of those `missing`: Stripe's keys are typed in Neoffice."""
	from commera.commera_payment_gateways import neoffice_stripe

	return neoffice_stripe.read_missing(settings, missing) if settings.doctype == STRIPE_SETTINGS else missing


def describe_connection(settings, read_only: bool) -> dict:
	"""What the card of Stripe says instead of its keys: whether they are test keys, and where they are typed."""
	from commera.commera_payment_gateways import neoffice_stripe

	if settings.doctype != STRIPE_SETTINGS:
		return {}
	connection = {} if read_only else neoffice_stripe.describe_connection(settings)
	return {"test_mode": neoffice_stripe.is_test_mode(settings), **connection}


def get_settings(gateway: str):
	return frappe.get_cached_doc(
		frappe.get_cached_value("Payment Gateway Profile", gateway, "gateway_settings")
	)


def find_missing(settings) -> str | None:
	"""In words, what a Swiss gateway lacks in the payments app; upstream's have no such thing to say."""
	return settings.find_missing() if hasattr(settings, "find_missing") else None


def describe_missing_account(settings, card: dict) -> list[str]:
	"""No field of a Swiss gateway is left blank, and its card read as ready where nothing could be paid with it."""
	absent = find_missing(settings)
	if not absent:
		return []
	card["readiness"] = [{"title": _("Not connected"), "description": absent}]
	return ["provider_account"]
