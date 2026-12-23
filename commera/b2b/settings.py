"""Wholesale access belongs to a customer account. Billing, credit and public price lists stay independent."""

import re  # //// Neoffice

import frappe
from frappe import _
from frappe.utils import cint, cstr  # //// Neoffice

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


def plain_line(value) -> str:
	"""//// Neoffice — a one-line name a buyer types keeps no "<" nor ">": Frappe then stores it unescaped."""
	return " ".join(cstr(value).replace("<", "").replace(">", "").split())


def plain_text(value) -> str:
	"""//// Neoffice — a message keeps all that was typed, without a tag in it: Frappe drops « <lou@…> » as one it does not
	know, and stores the « & » of the same text as « &amp; », which the pages escape again."""
	return re.sub(r"<(?=[A-Za-z/!?])", "< ", cstr(value).strip())


def validate_wholesale_list(name: str | None):
	if name and not frappe.db.exists("Price List", {"name": name, "selling": 1, "enabled": 1}):
		frappe.throw(_("Choose an active selling price list."))


# //// Neoffice — a list in a currency no market sells in would be saved on a screen and charged by no page.
def validate_sold_list(name: str | None):
	validate_wholesale_list(name)
	if name and not is_sold_in_a_market(name):
		currency = frappe.get_cached_value("Price List", name, "currency")
		frappe.throw(
			_("The store does not sell in {0}: choose a price list in the store's currency.").format(currency)
		)


def is_sold_in_a_market(name: str | None) -> bool:
	from commera.localization.markets import StorefrontMarkets
	from commera.utils import get_store_currency

	currencies = {get_store_currency()} | {market.currency for market in StorefrontMarkets.load().secondary}
	return any(sells_in(name, currency) for currency in currencies if currency)


# //// Neoffice — the buyer's customer, B2B on or off: the price list of their own record holds either way.
def get_buyer_customer():
	"""Read only the current buyer's linked customer. Catalog reads must never create a portal link."""
	if frappe.session.user == "Guest":
		return None
	from commera.core import get_existing_party_ref

	party = get_existing_party_ref(frappe.session.user)
	if not party or party[0] != "Customer" or party[2]:
		return None
	customer = frappe.get_cached_doc("Customer", party[1])
	if not customer.disabled and any(row.user == frappe.session.user for row in customer.portal_users):
		return customer
	return None


def get_wholesale_customer():
	return get_buyer_customer() if is_b2b_enabled() else None


# //// Neoffice — upstream knows the approved account alone; a group a shop for businesses admits makes a reseller too.
def is_reseller(customer, stamp: str | None = None) -> bool:
	"""Approved, or not refused and of a group admitted by the shop of `stamp`, else by this request's."""
	if not customer or not is_b2b_enabled():
		return False
	status = customer.get("commera_b2b_status")
	if status in ("Approved", "Rejected"):
		return status == "Approved"
	from commera import shop
	from commera.commera_b2b import audience

	party = {"quotation_to": "Customer", "party_name": customer.name, shop.STAMP_FIELD: stamp}
	return audience.is_reseller(frappe._dict(party))


# //// Neoffice — upstream reads one wholesale list; here the buyer's list wins over the shop's, so each is read apart.
def sells_in(name: str | None, currency: str) -> bool:
	if not name:
		return False
	prices = frappe.get_cached_value("Price List", name, ["enabled", "selling", "currency"], as_dict=True)
	return bool(prices and prices.enabled and prices.selling and prices.currency == currency)


# //// Neoffice — the buyer's own list, read before the shop's.
def get_own_list(currency: str, customer) -> str | None:
	return next((name for _source, name in get_own_lists(customer) if sells_in(name, currency)), None)


# //// Neoffice — the merchant reads on the customer's page where the list comes from (card.py).
def get_own_lists(customer) -> list:
	"""(source, list): a reseller's wholesale list, then the list of the buyer's record, then that of their group."""
	if not customer:
		return []  # //// Neoffice
	approved = is_b2b_enabled() and customer.get("commera_b2b_status") == "Approved"
	# //// Neoffice — each list with where it comes from.
	names = [("customer", customer.get("commera_b2b_price_list"))] if approved else []
	names.append(("customer", customer.get("default_price_list")))
	if group := customer.get("customer_group"):
		names.append(("group", frappe.get_cached_value("Customer Group", group, "default_price_list")))
	return [(source, name) for source, name in names if name]  # //// Neoffice


# //// Neoffice — the reseller's last resort, after the shop's list.
def get_default_wholesale_list(currency: str) -> str | None:
	name = frappe.get_cached_doc("Commera Settings").get("b2b_default_price_list")
	return name if sells_in(name, currency) else None


def get_b2b_context() -> dict:
	# //// Neoffice — the currency is read with the prices (MarketPrices.current): no resolver here.
	from commera.localization.market_prices import MarketPrices

	settings = frappe.get_cached_doc("Commera Settings")
	customer = get_wholesale_customer()
	status = customer.get("commera_b2b_status") if customer else ""
	approved = is_reseller(customer)  # //// Neoffice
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
