# //// Neoffice — added file (no upstream equivalent)
"""What Settings > Delivery says of the ERP Shipping Rule behind an option (delivery_options.py), and how its buyers get
their order: delivered, or collected in store."""

import frappe
from frappe.utils.data import cstr, flt

from commera.platform.roles import COMMERA_ADMIN, SHOP_OWNER_ROLES
from commera.sdk.checkout import list_pickup_locations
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
	places, awaiting = get_option_places(options), collected.get_rules_awaiting_place(rules)
	return {
		option.name: {
			"fixed_price": prices.get(option.custom_shipping_rule),
			"free_from": free_sums.get(option.custom_shipping_rule),
			# Switched off, it sells nothing: there is nothing to say yet.
			"without_vat": bool(option.enabled) and option.custom_shipping_rule in without_vat,
			"may_change_rule": may_change_rule,
			"collected_at": None,
			**places.get(option.name, {}),
			"awaits_place": bool(option.enabled) and option.custom_shipping_rule in awaiting,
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


def get_option_places(options: list[dict]) -> dict[str, dict]:
	"""{option: the name of the place where its buyers come, and whether they can still choose it}, for those collected in store."""
	if not collected.has_place_field():
		return {}
	filters = {"name": ["in", [option.name for option in options] or [""]], collected.PLACE: ["is", "set"]}
	rows = frappe.get_all(collected.SERVICE, filters=filters, fields=["name", collected.PLACE])
	open_places = get_open_places() if rows else set()
	return {
		row.name: {
			"collected_at": get_place_name(row[collected.PLACE]),
			"takes_pickups": row[collected.PLACE] in open_places,
		}
		for row in rows
	}


def get_place_name(warehouse: str) -> str:
	return frappe.db.get_value("Warehouse", warehouse, "warehouse_name")


def get_open_places() -> set[str]:
	"""Those the checkout lists."""
	return {place["id"] for place in list_pickup_locations()}


@frappe.whitelist()
def get_delivery_option_collection(name: str) -> dict:
	"""Whether the merchant says how the buyers of an option get their order, where they come, and the places to choose from."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))

	option = frappe.get_doc(collected.SERVICE, cstr(name))
	rule, place = option.get(collected.RULE_FIELD), option.get(collected.PLACE)
	# Nothing said yet, by the merchant nor by the ERP, is not "sent": the list then shows no choice.
	is_sent = collected.read_modes([rule]).get(rule) in collected.SENT
	return {
		"is_asked": collected.may_be_collected(option),
		"place": place or ("" if is_sent else None),
		"places": collected.get_places(collected.get_company(option)),
		"takes_pickups": bool(place) and place in get_open_places(),
	}


@frappe.whitelist(methods=["POST"])
def save_delivery_option_collection(name: str, place: str | None = None) -> dict:
	"""The buyers of an option come to `place` for their order: it takes pickups, and the option is offered no more. Without a
	place, the option is a delivery again. `left_open`: the place it leaves, when buyers can still choose it."""
	frappe.only_for(SHOP_OWNER_ROLES)
	frappe.has_permission(collected.SERVICE, ptype="write", throw=True)

	option = frappe.get_doc(collected.SERVICE, cstr(name))
	if place and not collected.may_be_collected(option):
		frappe.throw(frappe._("{0} has a price: only a free option can be a pickup.").format(option.title))
	collected.answer(option.name, cstr(place) or None)
	left = option.get(collected.PLACE)
	is_left_open = left and left != place and left in get_open_places()
	return get_delivery_option_collection(option.name) | {
		"left_open": get_place_name(left) if is_left_open else None
	}
