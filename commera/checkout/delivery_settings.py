import frappe
from frappe.utils import flt

from commera.gift_cards.checkout import get_shippable_base_net_total, has_gift_card_items, is_digital_only_doc
from commera.shipping.pricing import get_enabled_services


def get_delivery_configuration():
	shoe_arena_settings = frappe.get_cached_doc("Commera Settings")
	if not shoe_arena_settings.shipping_rule:
		return 0, 0
	shipping_rule = frappe.get_cached_doc("Shipping Rule", shoe_arena_settings.shipping_rule)
	if (
		not shipping_rule
		or shipping_rule.disabled
		or shipping_rule.calculate_based_on != "Net Total"
		or not shipping_rule.conditions
	):
		return 0, 0
	free_condition = next(
		(condition for condition in shipping_rule.conditions if condition.free_shipping), None
	)
	if not free_condition:
		condition = shipping_rule.conditions[0]
		return condition.shipping_amount, condition.to_value
	charge = next(
		(condition.shipping_amount for condition in shipping_rule.conditions if not condition.free_shipping),
		0,
	)
	return charge, free_condition.from_value


def get_free_delivery(doc) -> dict:
	"""Judged as the delivery is priced, on the total after every discount."""
	if is_digital_only_doc(doc):
		return {"free_delivery_above": None, "free_delivery_shortfall": 0}
	# //// Neoffice — upstream read the store's own rule alone. The options offered to this buyer count too, and the
	# //// sums are the ones they read, tax included or not (shipping/free_delivery.py).
	from commera.shipping.free_delivery import get_cart_free_delivery

	return get_cart_free_delivery(doc)
