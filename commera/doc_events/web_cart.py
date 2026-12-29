# //// Neoffice — added file (no upstream equivalent)
"""An open cart of the shop is always weighed by ERPNext's Pricing Rules, from the prices of its lists, a copy included.
A paid cart, its order, its deliveries and its invoices are never weighed again: they cost what the buyer paid."""

from contextlib import contextmanager

import frappe
from erpnext.accounts.doctype.pricing_rule.utils import (
	get_applied_pricing_rules,
	is_transaction_discount_changed,
)
from frappe.utils import flt

from commera import neo_core
from commera.cart_prices import MARKET_FIELD, get_document_prices, price_regular_lines
from commera.discounts import records
from commera.doc_events import given_lines
from commera.doc_events.cart_totals import CartTotals

# {what is made of an order: the link to it on the lines}
MADE_OF_AN_ORDER = {"Delivery Note": "against_sales_order", "Sales Invoice": "sales_order"}
# What a rule may write on a line
PRICE_FIELDS = (
	"price_list_rate",
	"discount_percentage",
	"discount_amount",
	"margin_type",
	"margin_rate_or_amount",
	"rate_with_margin",
	"rate",
)


class PaidPrices:
	"""Sales Order, Delivery Note, Sales Invoice: what is made of a paid cart costs what was paid, line by line."""

	def is_weighed(self) -> bool:
		return not is_of_the_shop(self)

	def before_validate(self):
		# Frappe has just emptied the box for anybody but a manager, and an app may weigh the whole sale from here on.
		if not self.is_weighed():
			self.ignore_pricing_rule = 1
		if above := getattr(super(), "before_validate", None):
			above()

	def set_missing_item_details(self, for_validate=False):
		# Asked again: the last order put on an invoice decides the box.
		if not self.is_weighed():
			stop_weighing(self)
		super().set_missing_item_details(for_validate)


class PaidOrder(PaidPrices):
	def set_missing_item_details(self, for_validate=False):
		named = self.get("pricing_rules")
		super().set_missing_item_details(for_validate)
		# ERPNext forgets which rules a document had once it no longer weighs them. The returns read them on the order.
		if named and self.get(MARKET_FIELD) and not self.is_weighed():
			self.pricing_rules = named


class WebCart(PaidOrder):
	"""Quotation: a cart is weighed as long as it is open, whoever made it, a copy of a paid one included. Not once it is paid, nor
	a quote asked for in the shop. The quotation a colleague types is left to the ERP."""

	def is_weighed(self) -> bool:
		if self.get(MARKET_FIELD):
			return self.docstatus == 0 and self.order_type == "Shopping Cart"
		return self.docstatus == 0 or not is_code_of_the_shop(self.coupon_code)

	def before_validate(self):
		# Read as received: the part of the codes leaves the amount next (discounts/pricing.py).
		self.flags.commera_discount_typed = is_transaction_discount_changed(self)
		given_lines.mark_gifts(self)
		super().before_validate()

	def on_update(self):
		if above := getattr(super(), "on_update", None):
			above()
		given_lines.note_gifts(self)

	def set_missing_item_details(self, for_validate=False):
		if not self.get(MARKET_FIELD):
			return super().set_missing_item_details(for_validate)
		if not self.is_weighed():
			named = [row.pricing_rules for row in self.items]
			super().set_missing_item_details(for_validate)
			# Its copy is a cart again: the rules it names are the ones to take off there.
			for row, rules in zip(self.items, named, strict=False):
				row.pricing_rules = rules
			return
		self.ignore_pricing_rule = 0
		# Written once every line is weighed: a price written on the first would count in the amount the second needs.
		answers = self.flags.commera_answers = []
		try:
			with weigh_the_lists(self):
				super().set_missing_item_details(for_validate)
		finally:
			self.flags.commera_answers = None
		for item, answer in answers:
			super().apply_pricing_rule_on_items(item, answer)

	def flag_zero_rates_entered(self):
		"""ERPNext keeps a rate of 0 typed with no discount. Nobody types one in a cart: 0 is a line not weighed yet."""
		super().flag_zero_rates_entered()
		if self.get(MARKET_FIELD) and self.is_weighed():
			for item in self.items:
				item.flags.keep_zero_rate = False

	def calculate_taxes_and_totals(self):
		if self.get(MARKET_FIELD) and self.is_weighed():
			CartTotals(self)
		else:
			super().calculate_taxes_and_totals()

	def apply_pricing_rule_on_items(self, item, answer):
		if not self.get(MARKET_FIELD):
			return super().apply_pricing_rule_on_items(item, answer)
		answer = put_right(item, answer)
		if self.flags.commera_answers is None or answer.get("price_or_product_discount") != "Price":
			return super().apply_pricing_rule_on_items(item, answer)
		self.flags.commera_answers.append((item, answer))


def stop_weighing(doc):
	"""ERPNext's own box, which it copies to what is made of the document. The lines typed beside keep the price they have."""
	doc.ignore_pricing_rule = 1
	saved = get_saved_lines(doc)
	for row in doc.items:
		if not get_applied_pricing_rules(row.pricing_rules):
			continue
		if kept := saved.get(get_key(row)):
			row.update({field: kept.get(field) for field in PRICE_FIELDS})
			# Saved with its code, which is taken off again after this, a return aside (discounts/pricing.py)
			code = 0 if doc.get("is_return") else flt(kept.get("custom_code_discount"))
			row.update({"discount_amount": flt(row.discount_amount) - code, "rate": flt(row.rate) + code})
		# A line that names a rule would have it taken off, and a margin kept apart is worked out again after each code.
		row.pricing_rules = None
		if row.get("margin_type") and flt(row.get("rate_with_margin")):
			row.price_list_rate = row.rate_with_margin
			row.update({"margin_type": None, "margin_rate_or_amount": 0, "rate_with_margin": 0})


def get_saved_lines(doc) -> dict:
	"""{line: as it was saved, naming no rule}. One names a rule now: the desk weighed it at a new date, for who cannot see the box."""
	before = doc.get_doc_before_save()
	lines = before.items if before else []
	return {get_key(row): row for row in lines if not get_applied_pricing_rules(row.pricing_rules)}


def get_key(row) -> tuple:
	return row.name, row.item_code, row.uom


def is_of_the_shop(doc) -> bool:
	"""The shop writes its market on the order; what is made of it only knows the order. One of the former shop is held to its
	price too, when it was given a code this shop has taken since: ERPNext no longer applies its rule, and would take it back."""
	if doc.get(MARKET_FIELD):
		return True
	if doc.doctype == "Sales Order":
		return was_sold_with_a_code(doc)
	orders = {row.get(MADE_OF_AN_ORDER.get(doc.doctype)) for row in doc.items} - {None, ""}
	if not orders:
		return False
	sold = frappe.get_all("Sales Order", {"name": ["in", list(orders)]}, [MARKET_FIELD, "coupon_code"])
	return any(order.get(MARKET_FIELD) or is_code_of_the_shop(order.coupon_code) for order in sold)


def was_sold_with_a_code(order) -> bool:
	"""It is confirmed, or its quotation or the order it amends had the code. One typed on it now is for the shop
	(discounts/neo_pricing.py)."""
	if not is_code_of_the_shop(order.coupon_code):
		return False
	if order.docstatus == 1 and not order.is_new():
		return True
	sources = {("Quotation", row.prevdoc_docname) for row in order.items} | {
		("Sales Order", order.amended_from)
	}
	return any(
		name and frappe.db.get_value(doctype, name, "coupon_code") == order.coupon_code
		for doctype, name in sources
	)


def is_code_of_the_shop(coupon: str | None) -> bool:
	return bool(coupon) and records.is_shop_rule(frappe.db.get_value("Coupon Code", coupon, "pricing_rule"))


def put_right(item, answer: dict) -> dict:
	"""A rule on several articles gives its price or its amount to the lines it names by their model, their group or their brand.
	ERPNext does it too since 26.12.2026 (is_named_by_rule). And a price in another currency was written as 0."""
	named = frappe.parse_json(answer.get("apply_rule_on_other_items") or "[]")
	if get_names(item, answer).intersection(named):
		answer = {**answer, "apply_rule_on_other_items": None}
	if answer.get("pricing_rule_for") == "Rate" and not answer.get("has_pricing_rule_for_rate"):
		answer = {**answer, "pricing_rule_for": None}
	return answer


def get_names(item, answer: dict) -> set[str]:
	"""What the rule may call the article of the line: its group, its brand, or its code and its model's."""
	field = answer.get("apply_rule_on") or "item_code"
	if field != "item_code":
		return {item.get(field)}
	return {item.item_code, frappe.get_cached_value("Item", item.item_code, "variant_of")} - {None, ""}


@contextmanager
def weigh_the_lists(cart):
	neo_core.fill_lines(cart)
	take_the_rules_off(cart)
	at_the_lists = count_the_lists(cart)
	totals = {field: cart.get(field) for field in at_the_lists}
	cart.update(at_the_lists)
	try:
		yield
	finally:
		cart.update(totals)


def take_the_rules_off(cart):
	"""Weighed from what a rule had given, one from an amount no longer applied to the price it had just set, and one that had
	ended or changed since was counted with the next. What one took off the whole sale, a code added, passed for typed by hand."""
	lines = cart.items
	on_the_sale = {row.pricing_rule for row in cart.pricing_rules if not (row.item_code or row.child_docname)}
	on_a_line = {
		row.idx: set(get_applied_pricing_rules(row.pricing_rules)) for row in lines if not row.is_free_item
	}
	no_price = get_rules_without_a_price(cart, on_the_sale.union(*on_a_line.values()))
	taken_off = on_the_sale - no_price and not cart.flags.commera_discount_typed
	for field in ("additional_discount_percentage", "discount_amount"):
		# Never empty: ERPNext 16 gives a new cart, unasked, what a rule only checks (apply_pricing_rule_on_transaction).
		cart.set(field, 0 if taken_off else flt(cart.get(field)))
	ruled = [row for row in lines if on_a_line.get(row.idx, set()) - no_price]
	if not ruled:
		return
	given = [{field: row.get(field) for field in PRICE_FIELDS} for row in ruled]
	cart.items = ruled
	try:
		for row in ruled:
			row.update(dict.fromkeys(PRICE_FIELDS))
		price_from_its_list(cart)
	finally:
		cart.items = lines
	for row, had in zip(ruled, given, strict=True):
		if row.price_list_rate:
			continue
		row.price_list_rate = had["price_list_rate"]
		# No list knows it: it costs what a colleague typed, and names no rule, or ERPNext 16 writes 0 once that one ends.
		if not flt(had["price_list_rate"]):
			row.update({**had, "pricing_rules": None})


def price_from_its_list(cart):
	"""From the lists of its market, or the one a colleague put it on, in the currency it is in."""
	prices = get_document_prices(cart)
	if prices.sale_price_list and cart.selling_price_list != prices.sale_price_list:
		prices = prices.with_list(cart.selling_price_list)
	price_the_lines(cart, prices)
	at = flt(cart.plc_conversion_rate), flt(cart.conversion_rate)
	if cart.price_list_currency != cart.currency and all(at):
		for row in cart.items:
			row.price_list_rate = flt(row.price_list_rate) * at[0] / at[1]


def price_the_lines(cart, prices):
	"""A list that sells an article by six refuses one piece, and the whole cart with it. A colleague's save goes on: the line that
	finds no price keeps its own."""
	try:
		return price_regular_lines(cart, prices)
	except frappe.ValidationError:
		frappe.clear_last_message()
	lines = cart.items
	try:
		for row in lines:
			cart.items = [row]
			try:
				price_regular_lines(cart, prices)
			except frappe.ValidationError:
				frappe.clear_last_message()
	finally:
		cart.items = lines


def get_rules_without_a_price(cart, names: set) -> set:
	"""Those that give an article, or only check what a colleague types: the price beside them is not theirs. Unless the rule
	was changed since the cart was saved: it may have been."""
	if not names:
		return set()
	filters = {"name": ["in", list(names)]}
	# The shop weighs a cart before it saves it
	if saved := (cart.get_doc_before_save() or cart).get("modified"):
		filters["modified"] = ["<=", saved]
	kinds = {"price_or_product_discount": "Product", "validate_applied_rule": 1}
	return set(frappe.get_all("Pricing Rule", filters, or_filters=kinds, pluck="name"))


def count_the_lists(cart) -> dict:
	"""The totals the condition of a rule can read: the goods at the prices of the lists, which no rule has moved yet."""
	lines = [row for row in cart.items if not row.is_free_item]
	worth = sum(flt(row.price_list_rate) * flt(row.qty) for row in lines)
	totals = dict.fromkeys(("total", "net_total", "grand_total", "rounded_total"), worth)
	at_the_company = worth * (flt(cart.conversion_rate) or 1)
	totals.update({f"base_{field}": at_the_company for field in totals})
	return {**totals, "total_qty": sum(flt(row.qty) for row in lines)}
