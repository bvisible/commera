# //// Neoffice — added file (no upstream equivalent). Which payment methods a buyer is offered.
"""commera_hooks["payment_methods"]: a method is offered where its own rules let it (method_rules.py)."""

from commera.checkout.cod import is_cod
from commera.commera_b2b.method_rules import has_rules, is_offered
from commera.commera_b2b.method_rules import is_reseller as is_reseller  # b2b/settings.py reads it from here
from commera.commera_b2b.offline import PICKUP
from commera.commera_payment_gateways.connectors import get_available_payment_modes


def filter_methods_by_audience(quotation, methods: list[str]) -> list[str]:
	offered = [method for method in methods if is_cod(method) or is_offered(quotation, method)]
	return keep_for_the_pickup(quotation, offered)


def may_pay_in_store(quotation) -> bool:
	"""Whether the checkout can say, before a place is chosen, that an order collected in store may be paid there."""
	if PICKUP not in get_available_payment_modes():
		return False
	return is_offered(quotation, PICKUP) if quotation else not has_rules(PICKUP)


def keep_for_the_pickup(quotation, methods: list[str]) -> list[str]:
	"""Paying in store is for an order collected there, and nobody pays such an order « on delivery » when the two are on."""
	if not quotation.get("custom_is_store_pickup"):
		return [method for method in methods if method != PICKUP]
	return [method for method in methods if not is_cod(method)] if PICKUP in methods else methods
