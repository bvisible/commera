# //// Neoffice — added file (no upstream equivalent)
"""From which sum a delivery is free: read from the delivery rules, never typed a second time."""

import math

# ERPNext compares a rule with the total before tax, in the company's currency; the page and the cart say the
# smallest sum their buyer reads (tax included or not, in their currency) that reaches the rule's.
import erpnext
import frappe
from erpnext.setup.utils import get_exchange_rate
from frappe.utils import cint, flt, getdate, nowdate
from frappe.utils.caching import request_cache
from frappe.utils.nestedset import get_ancestors_of

from commera.b2b.settings import get_buyer_customer
from commera.shipping.audience import keep_offered
from commera.shipping.coverage import get_store_shipping_rule, ships_to
from commera.shipping.pricing import get_enabled_services
from commera.shipping.rule_price import CONSTRAINTS
from commera.taxes import get_store_tax_context
from commera.taxes.service import SALES_TEMPLATE, get_shown_template
from commera.utils import get_store_company

NOTHING = {"free_delivery_above": None, "free_delivery_shortfall": 0}


def get_free_from(rule) -> float | None:
	"""The total before tax from which this rule charges nothing any more; None when it never does, or always does."""
	bands = list(read_bands(rule))
	starts = [low for low, _high, charge, unconditional in bands if not charge and unconditional and low > 0]
	if not starts:
		return None
	start = min(starts)
	charged_above = any(charge and high > start for _low, high, charge, _unconditional in bands)
	return None if charged_above else start


def read_bands(rule):
	"""(from, to, charge, whether the total alone decides) for each line of the rule that reads the total."""
	if rule.calculate_based_on == "Net Total":
		for row in rule.get("conditions") or []:
			# A band naming a delivery option prices that option alone.
			if not row.get("shipping_service"):
				charge = 0 if cint(row.get("free_shipping")) else flt(row.shipping_amount)
				yield flt(row.from_value), flt(row.to_value) or math.inf, charge, True
	elif rule.calculate_based_on == CONSTRAINTS:
		groups = {}
		for row in rule.get("condition_multiple_constraints") or []:
			groups.setdefault(row.condition_group, []).append(row)
		for rows in groups.values():
			prices = [row for row in rows if row.constraint_type == "Price"]
			low = max((flt(row.min_value) for row in prices), default=0)
			high = min((flt(row.max_value) for row in prices), default=math.inf)
			yield low, high, flt(rows[0].shipping_amount), len(prices) == len(rows)


def get_rules(buyer, company: str, country: str | None):
	"""The rules that price a delivery for this buyer: the store's, then those of the options offered to them."""
	store_rule = get_store_shipping_rule()
	options = [service.get("custom_shipping_rule") for service in keep_offered(buyer, get_enabled_services())]
	for name in dict.fromkeys(filter(None, [store_rule, *options])):
		rule = frappe.get_cached_doc("Shipping Rule", name)
		if rule.disabled or rule.shipping_rule_type != "Selling" or rule.company != company:
			continue
		if name != store_rule and not cint(rule.get("custom_offer_in_shop")):
			continue
		if not country or ships_to(name, country):
			yield rule


def is_charged_at(rule, total: float) -> bool:
	"""Whether a charged line still covers this very sum: ERPNext takes the first line that does."""
	return any(charge and low <= total <= high for low, high, charge, _unconditional in read_bands(rule))


def get_offered_rules(doc):
	"""The rules a cart can be delivered by, before its buyer gives an address."""
	company = doc.get("company") or get_store_company()
	return get_rules(doc, company, get_delivery_country(doc, company)) if company else []


def get_delivery_country(doc, company: str) -> str | None:
	address = doc.get("shipping_address_name")
	country = frappe.get_cached_value("Address", address, "country") if address else None
	return country or frappe.get_cached_value("Company", company, "country")


def get_lowest_start(buyer, company: str, country: str | None) -> tuple[float, bool] | None:
	"""The lowest sum that frees a delivery, and whether that very sum is still charged."""
	starts = [
		(start, is_charged_at(rule, start))
		for rule in get_rules(buyer, company, country)
		if (start := get_free_from(rule))
	]
	return min(starts, default=None)


def to_shown_sum(net: float, ratio: float, step: float) -> float:
	"""The smallest sum a shopper reads that reaches `net` once its tax is taken out."""
	steps = max(math.floor(flt(net * ratio / step, 6)) - 1, 0)
	while flt(steps * step / ratio, 2) < flt(net, 2):
		steps += 1
	return flt(steps * step, 2)


def get_step(currency: str) -> float:
	return flt(frappe.get_cached_value("Currency", currency, "smallest_currency_fraction_value")) or 0.01


# The product page: no cart yet, the buyer and the item alone.


def get_product_threshold(item_code: str | None, currency: str) -> float | None:
	"""What the page of this item promises: "Free delivery from …", in the currency it shows. Without an item, what the
	page of one that has no tax of its own does."""
	company = get_store_company()
	if not company:
		return None
	country = frappe.get_cached_value("Company", company, "country")
	lowest = get_lowest_start(get_buyer(), company, country)
	if not lowest:
		return None
	net = lowest[0]
	company_currency = erpnext.get_company_currency(company)
	if currency != company_currency:
		net = net / (flt(get_exchange_rate(currency, company_currency, nowdate(), "for_selling")) or math.inf)
	ratio = 1.0
	if get_store_tax_context()["prices_include_tax"]:
		rate = get_tax_rate(item_code, company)
		if rate is None:
			return None
		ratio += rate / 100
	return to_shown_sum(net, ratio, get_step(currency)) or None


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


# The cart: what it holds decides, taxes and discounts included.


def get_cart_free_delivery(doc) -> dict:
	"""What is still missing in the cart, in the sums its buyer reads. Judged as ERPNext's rule judges it."""
	company = doc.get("company") or get_store_company()
	if not company:
		return dict(NOTHING)
	lowest = get_lowest_start(doc, company, get_delivery_country(doc, company))
	if not lowest:
		return dict(NOTHING)
	net, still_charged = lowest
	conversion_rate = flt(doc.get("conversion_rate")) or 1
	ratio, step = get_cart_ratio(doc), get_step(doc.get("currency") or erpnext.get_company_currency(company))
	shortfall = flt(net - flt(doc.get("base_net_total")), 2) / conversion_rate
	missing = to_shown_sum(shortfall, ratio, step) if shortfall > 0 else 0
	return {
		"free_delivery_above": to_shown_sum(net / conversion_rate, ratio, step),
		"free_delivery_shortfall": step if still_charged and not shortfall else missing,
	}


def get_cart_ratio(doc) -> float:
	"""What the cart's prices hold for one franc before tax; 1 where tax is added at the end."""
	net_total = flt(doc.get("net_total"))
	if not net_total:
		return 1.0
	included = sum(
		flt(row.get("tax_amount_after_discount_amount"))
		for row in doc.get("taxes") or []
		if cint(row.get("included_in_print_rate"))
	)
	return 1 + included / net_total
