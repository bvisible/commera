"""The delivery options a cart can choose from, quoted for its parcels and address."""

import frappe
from frappe import _
from frappe.utils.data import cstr, flt

from commera import neo_cart_charges  # //// Neoffice
from commera.checkout.plugin_hooks import apply_delivery_option_hooks
from commera.discounts.shipping import apply_shipping_discounts
from commera.gift_cards.checkout import (
	get_shippable_base_net_total,
	get_shippable_items,
	get_shippable_net_total,
	is_digital_only_doc,
)
from commera.shipping.base_class import RateItem
from commera.shipping.coverage import get_store_shipping_rule  # //// Neoffice — see delivers
from commera.shipping.fee_vat import (  # //// Neoffice — the VAT of a fee
	drop_unchargeable_options,
	has_fee_vat,
)
from commera.shipping.item_specs import get_parcel_dimensions, get_shipping_specs
from commera.shipping.packing import get_packed_dimensions  # //// Neoffice — see get_cart_parcels
from commera.shipping.pricing import get_charge_amount as get_option_charge_amount
from commera.shipping.pricing import (
	has_delivery_options,
	has_rule_options,  # //// Neoffice — options priced by an ERP Shipping Rule
	quote_services,
)
from commera.shipping.rule_price import delivers  # //// Neoffice — replaces ships_to_address
from commera.shipping.shown_total import get_judged_total  # //// Neoffice
from commera.shipping.utils import get_address_payload

DEFAULT_ITEM_WEIGHT_KG = 0.5


def get_cart_shipping_options(quotation) -> dict:
	if not quotation or not quotation.items:
		return {"options": []}
	if is_digital_only_doc(quotation):
		return {"options": [], "digital_only": True}
	if neo_cart_charges.has_nothing_to_ship(quotation):  # //// Neoffice
		return {"options": [], "nothing_to_ship": True}
	if quotation.custom_is_store_pickup:
		return {"options": [], "store_pickup": True}
	if not has_delivery_options():
		if is_delivery_unavailable(quotation):
			return {"options": [], "unavailable": True}
		return {"options": [], "connector_missing": True}
	if not quotation.shipping_address_name:
		return {"options": [], "address_missing": True}

	try:
		options = get_delivery_options(quotation)
	except Exception:
		frappe.log_error(title="Shipping options could not be quoted")
		return {"options": [], "unavailable": True}

	if not options and is_delivery_unavailable(quotation):
		return {"options": [], "unavailable": True}
	return {"options": options, "selected": quotation.custom_delivery_option}


def is_delivery_unavailable(quotation) -> bool:
	"""No delivery option is chosen, and the store's Shipping Rule does not deliver to the shipping address."""
	if quotation.custom_is_store_pickup or quotation.custom_delivery_option or is_digital_only_doc(quotation):
		return False
	if neo_cart_charges.is_delivery_settled(quotation):  # //// Neoffice — see there
		return False
	from commera.shipping.audience import is_shut_out  # //// Neoffice — see shipping/audience.py

	if is_shut_out(quotation):  # //// Neoffice — every option is kept to other shops or groups
		return True
	# //// Neoffice — every paid option was dropped for want of VAT: the cart is not delivered for free.
	if (
		not has_fee_vat(quotation)
		and has_delivery_options()
		and neo_cart_charges.get_cart_rule_options(quotation) == []
	):
		return True
	shipping_rule = get_store_shipping_rule()
	# //// Neoffice — with no store rule, ERP-rule options are the only price: a cart none covers is not delivered.
	if not shipping_rule:
		# No address yet is nothing to judge: None, unlike an empty list, is not a refusal.
		return has_rule_options() and neo_cart_charges.get_cart_rule_options(quotation) == []
	return not delivers(quotation, shipping_rule)  # //// Neoffice — nor when the ERP cannot compute it


def get_delivery_options(quotation) -> list[dict]:
	return get_offered_options(quotation, get_quoted_options(quotation), strict=False)


def get_offered_options(quotation, options: list[dict], *, strict: bool) -> list[dict]:
	"""What the shopper pays for each quoted option, after plugins and then shipping discounts."""
	options = apply_shipping_discounts(quotation, apply_delivery_option_hooks(quotation, options, strict))
	return drop_unchargeable_options(quotation, options)  # //// Neoffice — none whose VAT is not known


def get_repriced_option(quotation) -> dict | None:
	"""The option the cart has, at today's price. None when a plugin no longer offers it."""
	options = get_quoted_options(quotation)
	# //// Neoffice — see keeps_its_stored_price: some options are gone once they are not quoted.
	is_quoted = any(option["title"] == quotation.custom_delivery_option for option in options)
	if not is_quoted and neo_cart_charges.keeps_its_stored_price(quotation):
		# No longer quotable for this address, so fall back to its stored price rather than lose the charge.
		amount = get_option_charge_amount(
			quotation.custom_delivery_option,
			get_cart_context(quotation),
			# Before its shipping discount, which the hooks below take off again.
			quoted_amount=flt(quotation.custom_delivery_charge) + flt(quotation.custom_shipping_discount),
			shipping_rule=get_store_shipping_rule(),
		)
		options = [
			*options,
			{
				"title": quotation.custom_delivery_option,
				"amount": amount,
				"provider": quotation.custom_shipping_provider,
				"service_code": quotation.custom_shipping_service_code,
			},
		]
	options = get_offered_options(quotation, options, strict=bool(quotation.flags.strict_plugin_fees))
	return next((option for option in options if option["title"] == quotation.custom_delivery_option), None)


def get_quoted_options(quotation) -> list[dict]:
	"""Live-quote every enabled delivery option for this cart.

	No origin is passed: one shared origin drops every option to its backup charge across countries.
	"""
	return quote_services(
		None,
		get_address_payload(quotation.shipping_address_name),
		get_cart_parcels(quotation),
		get_cart_context(quotation),
		cod=False,
		shipping_rule=get_store_shipping_rule(),
		quotation=quotation,  # //// Neoffice — the cart an ERP-rule option is priced from
	)


def copy_delivery_option_to_order(quotation_name: str, sales_order) -> None:
	"""Carry the paid-for delivery choice onto the Sales Order, so fulfilment books that exact service."""
	choice = frappe.db.get_value(
		"Quotation",
		quotation_name,
		[
			"custom_delivery_option",
			"custom_delivery_charge",
			"custom_shipping_provider",
			"custom_shipping_service_code",
		],
		as_dict=True,
	)
	if not (choice and choice.custom_delivery_option):
		return

	sales_order.custom_delivery_option = choice.custom_delivery_option
	sales_order.custom_delivery_charge = flt(choice.custom_delivery_charge)
	sales_order.custom_shipping_provider = choice.custom_shipping_provider
	sales_order.custom_shipping_service_code = choice.custom_shipping_service_code


def get_cart_context(quotation) -> dict:
	items = get_cart_items(quotation)
	customer = quotation.party_name if quotation.quotation_to == "Customer" else None
	base_net_total = get_shippable_base_net_total(quotation)
	net_total = get_shippable_net_total(quotation)
	return {
		"currency": quotation.currency,
		"conversion_rate": flt(quotation.conversion_rate) or 1.0,
		"base_net_total": base_net_total,
		"judged_total": get_judged_total(quotation),  # //// Neoffice — see shipping/shown_total.py
		"net_total": net_total,
		"grand_total": flt(quotation.grand_total),
		"discount_amount": flt(quotation.discount_amount),
		"weight": get_items_weight(items),
		"declared_value": net_total,
		"items": items,
		"customer": customer,
		"customer_group": frappe.get_cached_value("Customer", customer, "customer_group")
		if customer
		else None,
		"locale": frappe.local.lang,
	}


def get_items_weight(items: list[RateItem]) -> float:
	return flt(sum(item.qty * (item.weight or DEFAULT_ITEM_WEIGHT_KG) for item in items), 3)


def get_cart_items(quotation, specs: dict | None = None) -> list[RateItem]:
	shippable = get_shippable_items(quotation)
	if not shippable:
		return []
	specs = specs if specs is not None else get_cart_specs(quotation)
	return [get_rate_item(item, specs.get(cstr(item.item_code))) for item in shippable]


def get_cart_specs(quotation) -> dict[str, dict]:
	return get_shipping_specs({cstr(item.item_code) for item in get_shippable_items(quotation)})


def get_rate_item(item, specs) -> RateItem:
	return RateItem(
		item_code=item.item_code,
		item_name=cstr(item.item_name),
		product=(specs and specs["variant_of"]) or item.item_code,
		qty=abs(flt(item.qty)),
		weight=specs["weight"] if specs else 0.0,
		rate=flt(item.rate),
	)


def get_cart_parcels(quotation) -> list[dict]:
	specs = get_cart_specs(quotation)
	return [
		{
			**get_parcel_dimensions(list(specs.values())),
			# //// Neoffice — the parcel the ERP packs the cart into, when every line has its size.
			**get_packed_dimensions(quotation, specs),
			"weight": get_items_weight(get_cart_items(quotation, specs)) or DEFAULT_ITEM_WEIGHT_KG,
			"count": 1,
		}
	]


def get_shipping_phone(quotation) -> str | None:
	address = quotation.shipping_address_name or quotation.customer_address
	return (address and frappe.db.get_value("Address", address, "phone")) or quotation.contact_mobile


def find_option(quotation, delivery_option: str) -> dict:
	for option in get_delivery_options(quotation):
		if option["title"] == delivery_option:
			return option
	frappe.throw(_("Delivery option {0} is not available for this address.").format(delivery_option))
