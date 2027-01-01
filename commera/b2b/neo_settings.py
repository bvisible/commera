# //// Neoffice — added file (no upstream equivalent)
"""The price lists of a buyer: their own, those of their market, those a reseller sells at."""

import re

import frappe
from frappe import _
from frappe.utils import cstr

from commera.b2b import settings as upstream


def plain_line(value) -> str:
	"""A one-line name a buyer types keeps no "<" nor ">": Frappe then stores it unescaped."""
	return " ".join(cstr(value).replace("<", "").replace(">", "").split())


def plain_text(value) -> str:
	"""A message keeps all that was typed, without a tag in it: Frappe drops « <lou@…> » as one it does not
	know, and stores the « & » of the same text as « &amp; », which the pages escape again."""
	return re.sub(r"<(?=[A-Za-z/!?])", "< ", cstr(value).strip())


# A list in a currency no market sells in would be saved on a screen and charged by no page.
def validate_sold_list(name: str | None):
	upstream.validate_wholesale_list(name)
	if name and not is_sold_in_a_market(name):
		currency = frappe.get_cached_value("Price List", name, "currency")
		frappe.throw(
			_("The store does not sell in {0}: choose a price list in the store's currency.").format(currency)
		)


def is_sold_in_a_market(name: str | None) -> bool:
	from commera.localization.markets import StorefrontMarkets
	from commera.platform.store_config import get_store_currency

	currencies = {get_store_currency()} | {market.currency for market in StorefrontMarkets.load().secondary}
	return any(sells_in(name, currency) for currency in currencies if currency)


# The buyer's customer, B2B on or off: the price list of their own record holds either way.
def get_buyer_customer():
	"""Read only the current buyer's linked customer. Catalog reads must never create a portal link."""
	if frappe.session.user == "Guest":
		return None
	from commera.customers.party import get_existing_party_ref

	party = get_existing_party_ref(frappe.session.user)
	if not party or party[0] != "Customer" or party[2]:
		return None
	customer = frappe.get_cached_doc("Customer", party[1])
	if not customer.disabled and any(row.user == frappe.session.user for row in customer.portal_users):
		return customer
	return None


# Upstream knows the approved account alone; a group a shop for businesses admits makes a reseller too.
def is_reseller(customer, stamp: str | None = None) -> bool:
	"""Approved, or not refused and of a group admitted by the shop of `stamp`, else by this request's."""
	if not customer or not upstream.is_b2b_enabled():
		return False
	status = customer.get("commera_b2b_status")
	if status in ("Approved", "Rejected"):
		return status == "Approved"
	from commera import shop
	from commera.commera_b2b import audience

	party = {"quotation_to": "Customer", "party_name": customer.name, shop.STAMP_FIELD: stamp}
	return audience.is_reseller(frappe._dict(party))


# Upstream reads one wholesale list; here the buyer's list wins over the shop's, so each is read apart.
def sells_in(name: str | None, currency: str) -> bool:
	if not name:
		return False
	prices = frappe.get_cached_value("Price List", name, ["enabled", "selling", "currency"], as_dict=True)
	return bool(prices and prices.enabled and prices.selling and prices.currency == currency)


# The buyer's own list, read before the shop's.
def get_own_list(currency: str, customer) -> str | None:
	return next((name for _source, name in get_own_lists(customer) if sells_in(name, currency)), None)


# The merchant reads on the customer's page where the list comes from (card.py).
def get_own_lists(customer) -> list:
	"""(source, list): a reseller's wholesale list, then the list of the buyer's record, then that of their group."""
	if not customer:
		return []
	approved = upstream.is_b2b_enabled() and customer.get("commera_b2b_status") == "Approved"
	# each list with where it comes from.
	names = [("customer", customer.get("commera_b2b_price_list"))] if approved else []
	names.append(("customer", customer.get("default_price_list")))
	if group := customer.get("customer_group"):
		names.append(("group", frappe.get_cached_value("Customer Group", group, "default_price_list")))
	return [(source, name) for source, name in names if name]


# The reseller's last resort, after the shop's list.
def get_default_wholesale_list(currency: str) -> str | None:
	name = frappe.get_cached_doc("Commera Settings").get("b2b_default_price_list")
	return name if sells_in(name, currency) else None
