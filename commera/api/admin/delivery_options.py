# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt


import frappe
from frappe.utils.data import cint, cstr, flt  # //// Neoffice — flt

from commera.api.admin.docfields import get_editable_docfields
from commera.api.admin.settings import coerce_field_value
from commera.api.admin.shipping_rates import (
	delete_rule_row,
	get_rule_rows,
	get_store_rule_name,
	remove_option_bands,
	save_rule_row,
)
from commera.commera_b2b.method_rules import GROUPS_FIELD, SHOPS_FIELD  # //// Neoffice
from commera.roles import COMMERA_ADMIN, SHOP_OWNER_ROLES  # //// Neoffice
from commera.shipping.audience import attach_audience, read_rules, write_rules  # //// Neoffice
from commera.shipping.fee_vat import get_fee_vat_gap  # //// Neoffice
from commera.shipping.free_delivery import get_free_from  # //// Neoffice
from commera.shipping.providers import find_offline_profile, get_enabled_profiles, is_offline_provider
from commera.shipping.shown_total import ShopSums  # //// Neoffice
from commera.utils import get_store_currency

SERVICE_DOCTYPE = "Shipping Service"

ONE_COURIER = "One courier"

OPTION_FIELDS = (
	"name",
	"title",
	"description",
	"enabled",
	"courier_choice",
	"delivery_time",
	"provider",
	"service_code",
	"carrier",
	"markup_percent",
	"handling_fee",
	"backup_charge",
	# //// Neoffice — an option priced by an ERP Shipping Rule shows which one.
	"custom_shipping_rule",
)


# //// Neoffice — the ERP rule that asks the same price of every cart: the list then says the price, not the rule's name.
def get_fixed_prices(rules: list[str]) -> dict:
	filters = {"name": ["in", rules or [""]], "calculate_based_on": "Fixed", "disabled": 0}
	rows = frappe.get_all("Shipping Rule", filters=filters, fields=["name", "shipping_amount", "company"])
	return {
		row.name: {
			"amount": flt(row.shipping_amount),
			"currency": frappe.get_cached_value("Company", row.company, "default_currency"),
		}
		for row in rows
	}


# //// Neoffice — a rule typed in the ERP counts before tax: the list says the sum buyers read, and the rule's own.
def get_free_sums(rules: list[str]) -> dict:
	sums = ShopSums()
	names = frappe.get_all("Shipping Rule", {"name": ["in", rules or [""]], "disabled": 0}, pluck="name")
	starts = {name: get_free_from(frappe.get_cached_doc("Shipping Rule", name)) for name in names}
	return {name: {"net": net, "shown": sums.to_shown(net)} for name, net in starts.items() if net}


def build_options() -> list[dict]:
	options = frappe.get_all(SERVICE_DOCTYPE, fields=list(OPTION_FIELDS), order_by="enabled desc, title asc")
	# //// Neoffice — the shops and customer groups each option is offered to
	audience = {row["name"]: row for row in attach_audience([{"name": option.name} for option in options])}
	rules = [option.custom_shipping_rule for option in options if option.custom_shipping_rule]
	prices, free_sums = get_fixed_prices(rules), get_free_sums(rules)
	return [
		{
			**option,
			"is_live": not is_offline_provider(option.provider),
			"shops": audience[option.name][SHOPS_FIELD],  # //// Neoffice
			"customer_groups": audience[option.name][GROUPS_FIELD],  # //// Neoffice
			"fixed_price": prices.get(option.custom_shipping_rule),  # //// Neoffice
			"free_from": free_sums.get(option.custom_shipping_rule),  # //// Neoffice
		}
		for option in options
	]


def build_screen() -> dict:
	# //// Neoffice — who runs the shop reads and writes this screen; upstream keeps it to the System Manager
	read_only = not set(SHOP_OWNER_ROLES) & set(frappe.get_roles())
	if not read_only:
		frappe.has_permission(SERVICE_DOCTYPE, ptype="read", throw=True)

	return {
		"read_only": read_only,  # //// Neoffice
		"options": build_options(),
		"rule_rows": get_rule_rows(get_store_rule_name()),
		"providers": get_enabled_profiles(),
		"offline_provider": find_offline_profile(),
		"currency": get_store_currency(),
		"prices_include_tax": ShopSums().hold_tax,  # //// Neoffice — the sums of the steps are typed with their tax
		"fee_vat_gap": get_fee_vat_gap(),  # //// Neoffice — the rule to complete, if any
		"country": frappe.db.get_single_value("System Settings", "country"),
	}


def get_editable_docfield_map() -> dict:
	"""The docfields this screen renders, keyed by fieldname — the only ones a save may write."""
	return {
		docfield.fieldname: docfield for _group_label, docfield in get_editable_docfields(SERVICE_DOCTYPE)
	}


@frappe.whitelist()
def get_delivery_options() -> dict:
	frappe.only_for(("System Manager", COMMERA_ADMIN))  # //// Neoffice — reads only

	return build_screen()


@frappe.whitelist(methods=["POST"])
def save_delivery_option(name: str | None = None, values: dict | str | None = None) -> dict:
	"""Create a delivery option, or edit one; a blank `name` creates. Returns the refreshed screen.
	The title is fixed on edit: Sales Order.custom_delivery_option stores the title string, not a link."""
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice — the shop's admin too
	frappe.has_permission(SERVICE_DOCTYPE, ptype="write", throw=True)

	values = frappe.parse_json(values) if values else {}
	docfield_by_fieldname = get_editable_docfield_map()

	unknown_fieldnames = set(values) - set(docfield_by_fieldname)
	if unknown_fieldnames:
		frappe.throw(
			frappe._("{0} has no field {1}").format(SERVICE_DOCTYPE, ", ".join(sorted(unknown_fieldnames)))
		)

	if name:
		option = frappe.get_doc(SERVICE_DOCTYPE, cstr(name))
		if "title" in values and cstr(values["title"]) != option.title:
			frappe.throw(
				frappe._(
					"{0} cannot be renamed because its name is stored on every order already placed with it. "
					"Create a new delivery option instead."
				).format(frappe.bold(option.title))
			)
	else:
		option = frappe.new_doc(SERVICE_DOCTYPE)

	for fieldname, value in values.items():
		option.set(fieldname, coerce_field_value(docfield_by_fieldname[fieldname].fieldtype, value))

	if option.courier_choice != ONE_COURIER:
		option.service_code = None
	option.save()

	return build_screen()


# //// Neoffice — the shops and customer groups an option is offered to; none ticked means every one.
@frappe.whitelist()
def get_delivery_option_rules(name: str) -> dict:
	"""What an option is offered to, and what the merchant may choose from."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))

	return read_rules(cstr(name))


# //// Neoffice — the shop's admin too, as for the option itself.
@frappe.whitelist(methods=["POST"])
def save_delivery_option_rules(name: str, rules: dict | str) -> dict:
	"""Save the shops and customer groups of one option, those given only. Returns them as they stand."""
	frappe.only_for(SHOP_OWNER_ROLES)
	frappe.has_permission(SERVICE_DOCTYPE, ptype="write", throw=True)

	write_rules(cstr(name), frappe.parse_json(rules))
	return read_rules(cstr(name))


@frappe.whitelist(methods=["POST"])
def toggle_delivery_option(name: str, enabled: int | str) -> dict:
	"""Offer a delivery option at checkout, or stop offering it. Returns the refreshed screen."""
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice — the shop's admin too
	frappe.has_permission(SERVICE_DOCTYPE, ptype="write", throw=True)

	# Saved as a Document, never db_set: on_update is what clears the cached list checkout quotes from,
	# and a disabled option keeps being offered without it.
	option = frappe.get_doc(SERVICE_DOCTYPE, cstr(name))
	option.enabled = cint(enabled)
	option.save()

	return build_screen()


@frappe.whitelist(methods=["POST"])
def delete_delivery_option(name: str) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice — the shop's admin too
	frappe.has_permission(SERVICE_DOCTYPE, ptype="delete", throw=True)

	remove_option_bands(cstr(name))
	frappe.delete_doc(SERVICE_DOCTYPE, cstr(name))
	return build_screen()


@frappe.whitelist(methods=["POST"])
def save_shipping_rule_row(name: str | None = None, values: dict | str | None = None) -> dict:
	"""One price of an option, from an order total on. `shown_from` is that total as a buyer reads it, tax included when
	the shop's prices hold it; `from_value` the same before tax, for who has it already."""
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice — the shop's admin too

	save_rule_row(cstr(name) or None, frappe.parse_json(values) if values else {})
	return build_screen()


@frappe.whitelist(methods=["POST"])
def delete_shipping_rule_row(name: str) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice — the shop's admin too

	delete_rule_row(cstr(name))
	return build_screen()


@frappe.whitelist()
def preview_delivery(country: str, subtotal: float, weight: float = 0) -> list[dict]:
	"""Price local services with checkout's saved bands, without sending a test address to a carrier."""
	from math import isfinite

	from frappe import _

	from commera.localization.country_names import find_country  # //// Neoffice
	from commera.shipping.coverage import ships_to
	from commera.shipping.pricing import (
		get_band_value,
		get_covering_band,
		get_enabled_services,
		get_rule_bands,
		get_shipping_rule,
		price_row,
	)

	frappe.has_permission(SERVICE_DOCTYPE, ptype="read", throw=True)
	if not all(isfinite(value) and value >= 0 for value in (subtotal, weight)):
		frappe.throw(_("Enter a non-negative subtotal and weight."))
	# //// Neoffice — the merchant types « Suisse » as well as the record's own name, « Switzerland »
	country = find_country(country)
	if not country:
		frappe.throw(_("Choose a valid country."))

	rule = get_shipping_rule(get_store_rule_name())
	if rule and not ships_to(rule.name, country):
		return []

	# //// Neoffice — the subtotal is the one a buyer reads: it is priced as a cart of that sum is.
	subtotal = flt(subtotal / ShopSums().ratio, 2)
	cart = {"base_net_total": subtotal, "weight": weight, "conversion_rate": 1.0}
	bands = get_rule_bands(rule)
	value = get_band_value(rule, cart)
	results = []
	for service in get_enabled_services():
		if not is_offline_provider(service.get("provider")):
			continue
		band = get_covering_band(bands.get(service["name"]), value)
		row = price_row(service, None, cart, band)
		if row:
			results.append(row)
	return results
