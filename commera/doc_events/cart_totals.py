# //// Neoffice — added file (no upstream equivalent)
"""The totals of an open cart: a discount larger than the price of its line stops at 0.00, and a rule on the whole sale at the
price of the goods."""

import frappe
from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals
from frappe.utils import flt

from commera.doc_events.given_lines import is_open_cart

ON_THE_SALE = ("apply_discount_on", "additional_discount_percentage", "discount_amount")


class CartTotals(calculate_taxes_and_totals):
	def calculate_item_values(self):
		"""ERPNext takes what is left of the discount off the other articles, then off the delivery. A line a colleague types under
		0 for an article without a price is a reduction of theirs: it stays."""
		super().calculate_item_values()
		if below := [item for item in self.doc.items if flt(item.rate) < 0 < flt(item.price_list_rate)]:
			for item in below:
				item.update({"discount_percentage": 100, "rate": 0})
			super().calculate_item_values()


class HeldRule(frappe._dict):
	"""A rule that asks what the goods cost when ERPNext writes its amount on the cart, after every app has chosen. Another app
	may still change the prices of the lines: neoffice_theme leaves the discount of a customer when the shop gives more."""

	def __init__(self, rule, cart):
		super().__init__(rule)
		object.__setattr__(self, "cart", cart)  # beside the fields of the rule, not among them

	def get(self, field, default=None):
		value = super().get(field, default)
		if field != "discount_amount" or flt(value) <= flt(self.cart.net_total):
			return value
		return min(flt(value), get_goods(self.cart, self.apply_discount_on))


def stop_at_the_goods(doc, rules: list) -> list | None:
	"""ERPNext refused a cart worth less than the amount of a rule, and took from the delivery what the goods did not cover. Only
	the rule is held there: a gift card, kept in the same field, still pays the delivery, and what a colleague types stays."""
	if doc.doctype != "Quotation" or not is_open_cart(doc):
		return None
	coupon = doc.get("coupon_code") and frappe.db.get_value("Coupon Code", doc.coupon_code, "pricing_rule")

	def is_held(rule) -> bool:
		opened = not rule.coupon_code_based or rule.name == coupon  # every gift card of the shop has its rule
		return bool(flt(rule.discount_amount)) and opened and not rule.validate_applied_rule

	return [HeldRule(rule, doc) if is_held(rule) else rule for rule in rules]


def hold_after_the_lines(doc) -> None:
	"""The codes come after the rules: one that lowers the price of an article lowers what a rule on the whole sale may take."""
	if doc.doctype != "Quotation" or not is_open_cart(doc) or flt(doc.additional_discount_percentage):
		return
	written = {field: doc.get(field) for field in ON_THE_SALE}
	# a rule on the whole sale names no line
	rules = [] if doc.ignore_pricing_rule else doc.get("pricing_rules") or []
	if flt(doc.discount_amount) and any(not (rule.item_code or rule.child_docname) for rule in rules):
		goods = weigh_the_goods(doc, doc.apply_discount_on)
		doc.update({**written, "discount_amount": min(flt(written["discount_amount"]), goods)})


def get_goods(doc, on: str | None) -> float:
	written = {field: doc.get(field) for field in ON_THE_SALE}
	goods = weigh_the_goods(doc, on)
	doc.update(written)
	if flt(doc.discount_amount):
		doc.calculate_taxes_and_totals()
	return goods


def weigh_the_goods(doc, on: str | None) -> float:
	"""What the goods of this cart cost, on the total that a rule comes off. Its discount is left at 0."""
	doc.update({"additional_discount_percentage": 0, "discount_amount": 0})
	totals = CartTotals(doc)
	doc.apply_discount_on = on or doc.apply_discount_on
	goods = min(flt(totals.get_total_for_discount_amount()), flt(doc.grand_total))
	return flt(max(goods, 0), doc.precision("discount_amount"))
