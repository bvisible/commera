# //// Neoffice — added file (no upstream equivalent)
"""What Settings > Delivery says of the ERP Shipping Rule behind an option (delivery_options.py), and how its buyers get
their order: delivered, or collected in store."""

import frappe
from frappe.utils.data import cstr, flt

from commera.roles import COMMERA_ADMIN, SHOP_OWNER_ROLES
from commera.shipping import collected
from commera.shipping.fee_vat import get_rules_without_vat
from commera.shipping.free_delivery import get_free_from
from commera.shipping.shown_total import ShopSums


def get_rule_facts(options: list[dict]) -> dict[str, dict]:
	rules = [option.custom_shipping_rule for option in options if option.custom_shipping_rule]
	prices, free_sums = get_fixed_prices(rules), get_free_sums(rules)
	without_vat = get_rules_without_vat(rules)
	# Someone may run the shop and not the ERP's rules: the desk would send them to its home page.
	may_change_rule = bool(frappe.has_permission("Shipping Rule", "write"))
	places = get_place_names(options)
	return {
		option.name: {
			"fixed_price": prices.get(option.custom_shipping_rule),
			"free_from": free_sums.get(option.custom_shipping_rule),
			# Switched off, it sells nothing: there is nothing to say yet.
			"without_vat": bool(option.enabled) and option.custom_shipping_rule in without_vat,
			"may_change_rule": may_change_rule,
			"collected_at": places.get(option.name),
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


def get_place_names(options: list[dict]) -> dict[str, str]:
	"""{option: the name of the place where its buyers come}, for those collected in store."""
	if not collected.has_place_field():
		return {}
	filters = {"name": ["in", [option.name for option in options] or [""]], collected.PLACE: ["is", "set"]}
	rows = frappe.get_all(collected.SERVICE, filters=filters, fields=["name", collected.PLACE])
	return {
		row.name: frappe.db.get_value("Warehouse", row[collected.PLACE], "warehouse_name") for row in rows
	}


@frappe.whitelist()
def get_delivery_option_collection(name: str) -> dict:
	"""Whether the merchant says how the buyers of an option get their order, where they come, and the places to choose from."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))

	option = frappe.get_doc(collected.SERVICE, cstr(name))
	# Nothing said yet is not "sent": the list then shows no choice.
	said = collected.read_answers().get(option.get(collected.RULE_FIELD))
	return {
		"is_asked": collected.may_be_collected(option),
		"place": option.get(collected.PLACE) or ("" if said == "" else None),
		"places": collected.get_places(collected.get_company(option)),
	}


@frappe.whitelist(methods=["POST"])
def save_delivery_option_collection(name: str, place: str | None = None) -> dict:
	"""The buyers of an option come to `place` for their order: it takes pickups, and the option is offered no more. Without a
	place, the option is a delivery again."""
	frappe.only_for(SHOP_OWNER_ROLES)
	frappe.has_permission(collected.SERVICE, ptype="write", throw=True)

	option = frappe.get_doc(collected.SERVICE, cstr(name))
	if place and not collected.may_be_collected(option):
		frappe.throw(frappe._("{0} has a price: only a free option can be a pickup.").format(option.title))
	collected.answer(option.name, cstr(place) or None)
	return get_delivery_option_collection(option.name)
