"""Wholesale access belongs to a customer account. Billing, credit and public price lists stay independent."""

import frappe
from frappe import _
from frappe.utils import cint

from commera.b2b import neo_settings  # //// Neoffice

B2B_SETTINGS_FIELDS = (
	"b2b_enabled",
	"b2b_default_price_list",
	"b2b_require_po_number",
	# //// Neoffice — upstream's "b2b_allow_quotes" is read no more: who may ask is one choice for every buyer
	# //// (quote_settings.py, Settings, Checkout). To take back if upstream opens its quotes to everybody.
)


def is_b2b_enabled() -> bool:
	return bool(cint(frappe.get_cached_doc("Commera Settings").get("b2b_enabled")))


def is_b2b_quotes_enabled() -> bool:
	# //// Neoffice — everybody or the wholesale customers may ask: a reseller is one of both
	from commera.b2b.quote_settings import NOBODY, get_requesters

	return is_b2b_enabled() and get_requesters() != NOBODY


def validate_wholesale_list(name: str | None):
	if name and not frappe.db.exists("Price List", {"name": name, "selling": 1, "enabled": 1}):
		frappe.throw(_("Choose an active selling price list."))


def get_wholesale_customer():
	return neo_settings.get_buyer_customer() if is_b2b_enabled() else None  # //// Neoffice


def get_b2b_context() -> dict:
	# //// Neoffice — the currency is read with the prices (MarketPrices.current): no resolver here.
	from commera.localization.market_prices import MarketPrices

	settings = frappe.get_cached_doc("Commera Settings")
	customer = get_wholesale_customer()
	status = customer.get("commera_b2b_status") if customer else ""
	approved = neo_settings.is_reseller(customer)  # //// Neoffice
	# //// Neoffice — the list the storefront charges this reseller now, the shop's included.
	current = MarketPrices.current() if approved else None
	price_list = current.sale_price_list if current and current.wholesale else None
	allow_quotes = bool(is_b2b_quotes_enabled())
	return {
		"enabled": is_b2b_enabled(),
		"is_approved_buyer": approved,
		"b2b_status": status or "",
		"company_name": (customer.get("commera_b2b_company_name") or customer.customer_name)
		if status or approved  # //// Neoffice — a reseller by their group has no application
		else "",
		"require_po_number": bool(price_list and cint(settings.get("b2b_require_po_number"))),
		"price_list": price_list,
		"wholesale_available": bool(price_list),
		"allow_quotes": allow_quotes,
		"quotes_enabled": bool(approved and allow_quotes),
	}
