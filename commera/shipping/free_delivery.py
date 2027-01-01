# //// Neoffice — added file (no upstream equivalent)
"""From which sum a delivery is free: read from the delivery rules, never typed a second time. A rule counts before tax,
in the company's currency; the page and the cart say it in the sums their buyer reads (shown_total.py)."""

import erpnext
import frappe
from erpnext.setup.utils import get_exchange_rate
from frappe.utils import cint, flt, getdate, nowdate
from frappe.utils.caching import request_cache
from frappe.utils.nestedset import get_ancestors_of

from commera.b2b.neo_settings import get_buyer_customer
from commera.platform.store_config import get_store_company
from commera.shipping.audience import keep_offered
from commera.shipping.coverage import get_store_shipping_rule, ships_to
from commera.shipping.kept_rule import find_rule
from commera.shipping.pricing import get_enabled_services
from commera.shipping.shown_total import (
	get_cart_ratio,
	get_judged_total,
	get_shop_ratio,
	get_shown_goods,
	get_step,
	read_bands,
	to_shown_sum,
)
from commera.taxes.service import SALES_TEMPLATE, get_shown_template

NOTHING = {"free_delivery_above": None, "free_delivery_shortfall": 0}


def get_free_from(rule, option: str | None = None) -> float | None:
	"""The total before tax from which this rule charges nothing any more, by the bands it keeps for `option` when one is
	named; None when it never does, or always does."""
	bands = list(read_bands(rule, option))
	starts = [low for low, _high, charge, unconditional in bands if not charge and unconditional and low > 0]
	if not starts:
		return None
	start = min(starts)
	charged_above = any(charge and high > start for _low, high, charge, _unconditional in bands)
	return None if charged_above else start


def get_rules(buyer, company: str, country: str | None, offered=()):
	"""The rules that price a delivery for this buyer: the store's, those of the options offered to them, then `offered`."""
	store_rule = get_store_shipping_rule()
	options = [service.get("custom_shipping_rule") for service in keep_offered(buyer, get_enabled_services())]
	for name in dict.fromkeys(filter(None, [store_rule, *options, *offered])):
		rule = find_rule(name)
		if not rule or rule.disabled or rule.shipping_rule_type != "Selling" or rule.company != company:
			continue
		if name != store_rule and not cint(rule.get("custom_offer_in_shop")):
			continue
		if not country or ships_to(name, country):
			yield rule


def get_offered_rules(doc):
	"""The rules a cart can be delivered by, before its buyer gives an address."""
	company = doc.get("company") or get_store_company()
	return get_rules(doc, company, get_delivery_country(doc, company)) if company else []


def get_delivery_country(doc, company: str) -> str | None:
	address = doc.get("shipping_address_name")
	country = frappe.get_cached_value("Address", address, "country") if address else None
	return country or frappe.get_cached_value("Company", company, "country")


def get_lowest_start(buyer, company: str, country: str | None, offered=()) -> float | None:
	"""The lowest sum before tax that frees a delivery for this buyer, whichever option they are offered it by."""
	options = [None, *(service["name"] for service in keep_offered(buyer, get_enabled_services()))]
	starts = [
		get_free_from(rule, option)
		for rule in get_rules(buyer, company, country, offered)
		for option in options
	]
	return min(filter(None, starts), default=None)


# The product page: no cart yet, the buyer alone.


def get_product_threshold(currency: str, offered=()) -> float | None:
	"""What every product page promises: "Free delivery from …", in the currency it shows, one sum for the whole shop. The
	takeover asks it with the rules it is about to offer (`offered`)."""
	company = get_store_company()
	if not company:
		return None
	country = frappe.get_cached_value("Company", company, "country")
	start = get_lowest_start(get_buyer(), company, country, offered)
	ratio = get_shop_ratio(company) if start else None
	if not ratio:
		return None
	company_currency = erpnext.get_company_currency(company)
	if currency != company_currency:
		rate = flt(get_exchange_rate(currency, company_currency, nowdate(), "for_selling"))
		if not rate:
			return None
		ratio /= rate
	return to_shown_sum(start, ratio, get_step(currency))


def get_buyer() -> frappe._dict:
	"""What `keep_offered` reads of a cart, for a shopper who has none yet."""
	customer = get_buyer_customer()
	return frappe._dict(quotation_to="Customer", party_name=customer.name) if customer else frappe._dict()


def get_tax_rate(item_code: str | None, company: str) -> float | None:
	"""The percentage inside this item's price; None when the shop's tax cannot be told without an address."""
	template = get_page_template(company)
	if not template:
		return None
	own_rates = get_own_rates(item_code, company) if item_code else {}
	rows = [
		row
		for row in frappe.get_cached_doc(SALES_TEMPLATE, template).taxes
		if row.charge_type == "On Net Total"
	]
	return sum(flt(own_rates.get(row.account_head, row.rate)) for row in rows)


@request_cache
def get_page_template(company: str) -> str | None:
	"""Asked once for a whole list of products: the Tax Rules are read from the database."""
	return get_shown_template(company)


def get_own_rates(item_code: str, company: str) -> dict[str, float]:
	"""The rates of the item's own tax template, else of the nearest group above it, as ERPNext looks for one."""
	item_group = frappe.get_cached_value("Item", item_code, "item_group")
	if not item_group:
		return {}
	rates = read_rates("Item", item_code, company)
	return get_group_rates(item_group, company) if rates is None else rates


@request_cache
def get_group_rates(item_group: str, company: str) -> dict[str, float]:
	"""Read once for a whole list of products."""
	for group in [item_group, *get_ancestors_of("Item Group", item_group)]:
		if (rates := read_rates("Item Group", group, company)) is not None:
			return rates
	return {}


def read_rates(doctype: str, name: str, company: str) -> dict[str, float] | None:
	rows = frappe.get_all(
		"Item Tax",
		filters={"parenttype": doctype, "parent": name, "tax_category": ("in", ("", None))},
		fields=["item_tax_template", "valid_from"],
		order_by="valid_from desc, idx asc",
	)
	for row in rows:
		started = not row.valid_from or getdate(row.valid_from) <= getdate()
		template = row.item_tax_template
		if started and frappe.get_cached_value("Item Tax Template", template, "company") == company:
			details = frappe.get_cached_doc("Item Tax Template", template).taxes
			return {detail.tax_type: flt(detail.tax_rate) for detail in details}
	return None


# The cart: what it holds decides, discounts included.


def get_cart_free_delivery(doc) -> dict:
	"""What is still missing in the cart, in the sums its buyer reads. Judged as the delivery itself is priced."""
	company = doc.get("company") or get_store_company()
	start = get_lowest_start(doc, company, get_delivery_country(doc, company)) if company else None
	if not start:
		return dict(NOTHING)
	above = to_shown_sum(
		start, get_cart_ratio(doc), get_step(doc.get("currency") or erpnext.get_company_currency(company))
	)
	reached = get_judged_total(doc) >= start
	return {
		"free_delivery_above": above,
		"free_delivery_shortfall": 0 if reached else flt(above - get_shown_goods(doc), 2),
	}
