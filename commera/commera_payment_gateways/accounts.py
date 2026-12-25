# //// Neoffice — added file (no upstream equivalent). The account behind each payment method: upstream's methods hold
# //// their keys in their own settings, the Swiss ones have theirs in the payments app, where it can be missing.
"""Which methods can be paid with, and what the merchant reads of one that cannot. Upstream's list and card ask it."""

import frappe
from frappe import _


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
	return [gateway for gateway in gateways if not find_missing(get_settings(gateway))]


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
