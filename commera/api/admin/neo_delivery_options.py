# //// Neoffice — added file (no upstream equivalent)
"""What Settings > Delivery says of the ERP Shipping Rule behind an option (delivery_options.py)."""

import frappe
from frappe.utils.data import flt

from commera.shipping.fee_vat import get_rules_without_vat
from commera.shipping.free_delivery import get_free_from
from commera.shipping.shown_total import ShopSums


def get_rule_facts(options: list[dict]) -> dict[str, dict]:
	rules = [option.custom_shipping_rule for option in options if option.custom_shipping_rule]
	prices, free_sums = get_fixed_prices(rules), get_free_sums(rules)
	without_vat = get_rules_without_vat(rules)
	# Someone may run the shop and not the ERP's rules: the desk would send them to its home page.
	may_change_rule = bool(frappe.has_permission("Shipping Rule", "write"))
	return {
		option.name: {
			"fixed_price": prices.get(option.custom_shipping_rule),
			"free_from": free_sums.get(option.custom_shipping_rule),
			# Switched off, it sells nothing: there is nothing to say yet.
			"without_vat": bool(option.enabled) and option.custom_shipping_rule in without_vat,
			"may_change_rule": may_change_rule,
		}
		for option in options
	}


def get_fixed_prices(rules: list[str]) -> dict:
	"""The rules that ask the same price of every cart: the list then says the price, not the rule's name."""
	filters = {"name": ["in", rules or [""]], "calculate_based_on": "Fixed", "disabled": 0}
	rows = frappe.get_all("Shipping Rule", filters=filters, fields=["name", "shipping_amount", "company"])
	return {
		row.name: {
			"amount": flt(row.shipping_amount),
			"currency": frappe.get_cached_value("Company", row.company, "default_currency"),
		}
		for row in rows
	}


def get_free_sums(rules: list[str]) -> dict:
	"""A rule typed in the ERP counts before tax: the list says the sum buyers read, and the rule's own."""
	sums = ShopSums()
	names = frappe.get_all("Shipping Rule", {"name": ["in", rules or [""]], "disabled": 0}, pluck="name")
	starts = {name: get_free_from(frappe.get_cached_doc("Shipping Rule", name)) for name in names}
	return {name: {"net": net, "shown": sums.to_shown(net)} for name, net in starts.items() if net}
