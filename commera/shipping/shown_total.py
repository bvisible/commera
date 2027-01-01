# //// Neoffice — added file (no upstream equivalent)
"""The sum a shopper reads, and what a delivery rule makes of it.

ERPNext compares a rule with the total before tax: lines rounded one by one, then added up. A shop that shows its prices
with their tax says « free delivery from CHF 100 », and CHF 100 of goods are worth 92.51, 92.50 or 92.48 before tax
depending on how they are split, more when some are at a reduced rate. No sum written in the rule keeps that promise for
every cart. The shop therefore takes the tax out of the whole sum its buyer reads, once and at the highest rate it sells
at, on the page as in the cart. A cart ERPNext itself finds high enough is, too."""

import math
from contextlib import contextmanager
from functools import wraps

import erpnext
import frappe
from frappe.utils import cint, flt, getdate

from commera.platform.store_config import get_store_company
from commera.shipping.coverage import get_store_shipping_rule
from commera.storefront.cache import get_epoch_cached

CONSTRAINTS = "Multiple Constraints"
SALES_TEMPLATE, ITEM_TEMPLATE = "Sales Taxes and Charges Template", "Item Tax Template"
CARD_PART = "custom_gift_card_discount"
# A document made from the order has no such field: the link of its rows to the order.
ORDER_LINKS = {"Sales Invoice": "sales_order", "Delivery Note": "against_sales_order"}
# Puts a sum past the line that ends at it, into the free one that starts there.
JUST_ABOVE = 0.001


# Between the two sums


def to_shown_sum(net: float, ratio: float, step: float) -> float:
	"""The smallest sum a shopper reads that reaches `net` once its tax is taken out. Of two sums in a row worth the
	same before tax, the rounder one: 100.00 rather than 99.99."""
	steps = max(math.floor(flt(net * ratio / step, 6)) - 1, 0)
	# Rounded first, as the sum below is: 9699 x 0.01 is a hair above 96.99, and rounds the other way at half a cent.
	while flt(flt(steps * step, 2) / ratio, 2) < flt(net, 2):
		steps += 1
	shown, following = flt(steps * step, 2), flt((steps + 1) * step, 2)
	same = shown and flt(following / ratio, 2) == flt(shown / ratio, 2)
	return following if same and count_round(following) > count_round(shown) else shown


def count_round(amount: float) -> int:
	cents = cint(flt(amount * 100, 0))
	return sum(not cents % size for size in (5, 10, 50, 100))


def to_net_sum(shown: float, ratio: float, step: float) -> float:
	"""The lowest sum before tax for which the shop says `shown`."""
	if ratio == 1:
		return flt(shown)
	net = flt(math.floor(flt(shown / ratio * 100, 6)) / 100, 2)
	return net if to_shown_sum(net, ratio, step) == shown else flt(shown / ratio, 2)


def get_step(currency: str) -> float:
	"""The smallest coin of the currency: no sum is said that nobody can pay."""
	return flt(frappe.get_cached_value("Currency", currency, "smallest_currency_fraction_value")) or 0.01


# What the prices hold for one franc before tax


def get_shop_ratio(company: str) -> float | None:
	"""For the pages, before a cart: 1 where the tax is added at the end, None when it cannot be told without an address."""
	from commera.taxes.shown_basis import get_rule_key

	return get_epoch_cached(
		"shop_ratio",
		(company, *get_rule_key()),
		("catalog", "prices", "shop"),
		lambda: read_shop_ratio(company),
		ttl=300,
	)


def read_shop_ratio(company: str) -> float | None:
	# The taxes import the cart's charges, which import this module.
	from commera.taxes.service import get_shown_template, is_store_tax_enabled
	from commera.taxes.shown_basis import get_customer, in_primary_market

	if not is_store_tax_enabled(company):
		return 1.0
	basis = frappe.db.get_single_value("Commera Settings", "prices_include_tax")
	template = get_shown_template(company)
	if not template:
		return None if basis == "Yes" and in_primary_market() else 1.0
	rows = [row.as_dict() for row in frappe.get_cached_doc(SALES_TEMPLATE, template).taxes]
	if basis:  # The cart's rows follow the setting too (cart_taxes.apply_price_basis).
		rows = [row | {"included_in_print_rate": basis == "Yes"} for row in rows]
	customer = get_customer()
	return get_highest_ratio(
		get_included_rows({"taxes": map(frappe._dict, rows)}), company, customer and customer.tax_category
	)


def get_cart_ratio(doc) -> float:
	"""The same for a cart, whose sums are in its own currency. Read from the document alone: the order and the invoice are
	computed by others than its buyer. An address abroad may change its tax; the cart then says its own sum."""
	return get_own_ratio(doc) / (flt(doc.get("conversion_rate")) or 1)


def get_own_ratio(doc) -> float:
	category = doc.get("tax_category")
	if not category and doc.get("quotation_to") == "Customer" and doc.get("party_name"):
		# The quick preview of a cart (discounts/preview.py) leaves it out.
		category = frappe.get_cached_value("Customer", doc.party_name, "tax_category")
	return get_highest_ratio(get_included_rows(doc), doc.get("company"), category)


def get_included_rows(doc) -> list:
	return [
		row
		for row in doc.get("taxes") or []
		if cint(row.get("included_in_print_rate")) and row.get("charge_type") == "On Net Total"
	]


def get_highest_ratio(rows: list, company: str, tax_category: str | None = None) -> float:
	"""The highest rate these rows take on any goods of the shop: another item may join the cart, at another rate."""
	if not rows:
		return 1.0
	owns = [{}, *get_item_rates(company, tax_category)]
	return 1 + max(sum(flt(own.get(row.account_head, row.rate)) for row in rows) for own in owns) / 100


def get_item_rates(company: str, tax_category: str | None = None) -> list[dict[str, float]]:
	"""The rates of the tax templates in force on an item or a group, by account, for buyers of this tax category."""
	key = (company, tax_category or "")
	return get_epoch_cached(
		"item_tax_rates", key, ("catalog", "prices", "shop"), lambda: read_item_rates(*key), ttl=300
	)


def read_item_rates(company: str, tax_category: str) -> list[dict[str, float]]:
	"""As ERPNext chooses: the rows of this very tax category, and of those the last ones started."""
	usable = frappe.get_all(ITEM_TEMPLATE, {"company": company, "disabled": 0}, pluck="name")
	rows = frappe.get_all(
		"Item Tax",
		{"parenttype": ("in", ("Item", "Item Group")), "item_tax_template": ("in", usable)},
		["parenttype", "parent", "item_tax_template", "tax_category", "valid_from"],
	)
	today, in_force = getdate(), {}
	for row in rows:
		start, owner = getdate(row.valid_from or "1900-01-01"), (row.parenttype, row.parent)
		if (row.tax_category or "") != tax_category or start > today:
			continue
		last, names = in_force.get(owner, (start, set()))
		if start >= last:
			in_force[owner] = (
				start,
				names | {row.item_tax_template} if start == last else {row.item_tax_template},
			)
	return [
		{row.tax_type: flt(row.tax_rate) for row in frappe.get_cached_doc(ITEM_TEMPLATE, name).taxes}
		for name in set().union(*(names for _start, names in in_force.values()))
	]


# What a merchant types and reads


class ShopSums:
	"""The shop's own sums, in its company's currency: with their tax where its prices hold it, else before tax."""

	def __init__(self):
		company = get_store_company()
		self.ratio = (get_shop_ratio(company) if company else None) or 1.0
		self.step = get_step(erpnext.get_company_currency(company)) if company else 0.01

	@property
	def hold_tax(self) -> bool:
		return self.ratio != 1

	def to_shown(self, net: float) -> float:
		return to_shown_sum(flt(net), self.ratio, self.step) if self.hold_tax else flt(net)

	def to_net(self, shown: float) -> float:
		return to_net_sum(flt(shown), self.ratio, self.step)


# What a rule compares


def get_shown_goods(doc) -> float:
	"""What the buyer reads of the goods, after every discount and before delivery and fees."""
	total, discount, card = flt(doc.get("total")), flt(doc.get("discount_amount")), get_card_part(doc)
	if not get_included_rows(doc):
		net = flt(doc.get("net_total"))
		return flt(net + (total - net) * card / discount, 2) if card else net
	ratio = get_own_ratio(doc) if doc.get("apply_discount_on") == "Net Total" else 1
	return flt(total - (discount - card) * ratio, 2)


def get_card_part(doc) -> float:
	"""What a gift card put in `discount_amount` (commera_loyalty/cart.py): it pays the goods, they are worth no less."""
	discount, link = max(flt(doc.get("discount_amount")), 0), ORDER_LINKS.get(doc.get("doctype"))
	if link:
		return get_card_part_of(discount, {row.get(link) for row in doc.get("items") or [] if row.get(link)})
	return min(flt(doc.get(CARD_PART)), discount)


def get_card_part_of(discount: float, orders: set[str]) -> float:
	"""An invoice may carry a part of its orders' discounts, and one added at the desk: the cards paid their own sum, no more."""
	if not orders or not frappe.get_meta("Sales Order").has_field(CARD_PART):
		return 0
	taken = frappe.get_all("Sales Order", {"name": ("in", list(orders))}, ["discount_amount", CARD_PART])
	whole = sum(flt(order.discount_amount) for order in taken)
	cards = sum(flt(order.get(CARD_PART)) for order in taken)
	return min(discount * cards / whole, cards, discount) if whole > 0 else 0


def get_judged_total(doc, rule=None) -> float:
	"""The total before tax a delivery rule is compared with, in the company's currency."""
	total = max(flt(doc.get("base_net_total")), flt(get_shown_goods(doc) / get_cart_ratio(doc), 2))
	return total + JUST_ABOVE if rule and starts_free_at(rule, total) else total


def starts_free_at(rule, total: float) -> bool:
	"""« 0 to 100: 9 », then « from 100: nothing »: ERPNext takes the first line at 100, the shop says « from 100 »."""
	return any(low == total and not charge and alone for low, _high, charge, alone in read_bands(rule))


def charges_nothing(rule, value: float) -> bool:
	"""ERPNext takes the first line that covers the value: ticked « free », whatever amount was left in it."""
	for row in rule.get("conditions") or []:
		if flt(row.from_value) <= value and (not flt(row.to_value) or value <= flt(row.to_value)):
			return bool(cint(row.get("free_shipping")))
	return False


@contextmanager
def judging(rule, doc):
	"""ERPNext's own computation of a rule reads `base_net_total`: it finds the shop's total there meanwhile."""
	before = doc.base_net_total
	doc.base_net_total = get_judged_total(doc, rule)
	try:
		yield
	finally:
		doc.base_net_total = before


def judges_as_the_shop_says(apply):
	"""For the store's own rule, which ERPNext applies by itself to the cart, the order and the invoice. Any other rule
	is applied as ERPNext does."""

	@wraps(apply)
	def wrapper(rule, doc):
		name = getattr(rule, "name", None)
		if not name or name != get_store_shipping_rule():
			return apply(rule, doc)
		with judging(rule, doc):
			return apply(rule, doc)

	return wrapper


def read_bands(rule, option: str | None = None):
	"""(from, to, charge, whether the total alone decides) for each line of the rule that reads the total. A band naming
	a delivery option prices that `option` alone."""
	if rule.calculate_based_on == "Net Total":
		for row in rule.get("conditions") or []:
			if (row.get("shipping_service") or None) == option:
				charge = 0 if cint(row.get("free_shipping")) else flt(row.shipping_amount)
				yield flt(row.from_value), flt(row.to_value) or math.inf, charge, True
	elif rule.calculate_based_on == CONSTRAINTS and not option:
		groups = {}
		for row in rule.get("condition_multiple_constraints") or []:
			groups.setdefault(row.condition_group, []).append(row)
		for rows in groups.values():
			prices = [row for row in rows if row.constraint_type == "Price"]
			low = max((flt(row.min_value) for row in prices), default=0)
			high = min((flt(row.max_value) for row in prices), default=math.inf)
			yield low, high, flt(rows[0].shipping_amount), len(prices) == len(rows)
