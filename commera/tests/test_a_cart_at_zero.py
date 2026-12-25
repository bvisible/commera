# //// Neoffice — added file (no upstream equivalent)
"""What costs 0.00 in a cart, and what does not. A line stops there: what is left of its discount is lost."""

import frappe

from commera.core import COD_PAYMENT_MODE
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout
from commera.tests import ignore_erp_rule_options
from commera.tests.test_checkout_charges import SHIPPING_AMOUNT, ShippingRuleTestCase
from commera.tests.test_sdk_checkout import BILLING_ADDRESS

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas
	from contextlib import nullcontext as as_role

TOO_MUCH = {"rate_or_discount": "Discount Amount", "discount_amount": 150}
ALL_OF_IT = {"rate_or_discount": "Discount Percentage", "discount_percentage": 100}


class TestACartAtZero(ShippingRuleTestCase):
	def setUp(self):
		super().setUp()
		self.set_settings(shipping_rule=None, cod_enabled=1, cod_charge=0, custom_checkout_terms=None)
		ignore_erp_rule_options(self)
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)  # the site's own
		self.other = self.create_item(sale_rate=60)
		self.item = self.create_item(sale_rate=100)
		for item in (self.item, self.other):
			self.list_item(item)

	def make_rule(self, **values):
		if not values:
			return super().make_rule()  # the delivery of the class
		rule = {"doctype": "Pricing Rule", "title": "ZZ at zero", "selling": 1, "apply_on": "Item Code"}
		rule["currency"] = frappe.get_cached_value("Company", self.company, "default_currency")
		return frappe.get_doc({**rule, **values}).insert(ignore_permissions=True)

	def fill(self, *items) -> dict:
		"""The shopper's cart, with one more of each of these."""
		frappe.set_user(self.shopper)
		cart_sdk.add_lines([{"item_code": item, "qty": 1} for item in items])
		state = checkout.set_addresses(BILLING_ADDRESS)
		self.cart = state["cart"]
		return state

	def place(self, state) -> "frappe.model.document.Document":
		total = state["summary"]["total"]
		session = checkout.start_payment(COD_PAYMENT_MODE if total else "", total, state["version"])
		name = checkout.complete(session["reference_id"])["order"]["name"]
		frappe.set_user("Administrator")
		return frappe.get_doc("Sales Order", name)

	def bill(self, order):
		"""Its invoice, made with a free order and by the merchant for the others."""
		from commera.compat import make_sales_invoice

		made = frappe.get_all("Sales Invoice Item", {"sales_order": order.name}, pluck="parent", limit=1)
		if made:
			return frappe.get_doc("Sales Invoice", made[0])
		if order.docstatus == 0:
			with as_role("sales_user"):
				frappe.get_doc("Sales Order", order.name).submit()
		with as_role("accountant"):
			invoice = make_sales_invoice(order.name).insert()
			return frappe.get_doc("Sales Invoice", invoice.name).save()

	def rates(self, doc) -> dict:
		return {row.item_code: row.rate for row in doc.items}

	def test_an_address_given_twice_leaves_the_price(self):
		"""ERPNext kept the 0 of a line not weighed yet for a price typed: the order was placed for nothing."""
		self.fill(self.item)
		state = checkout.set_addresses(BILLING_ADDRESS)
		self.assertEqual(state["summary"]["total"], 100)
		self.assertEqual(self.place(state).grand_total, 100)

	def test_an_article_given_with_another_has_its_price_once_that_one_is_taken_out(self):
		on_the_first = {"apply_rule_on_other": "Item Code", "other_item_code": self.item}
		self.make_rule(**ALL_OF_IT, **on_the_first, items=[{"item_code": self.other}])
		self.assertEqual(self.fill(self.item, self.other)["summary"]["total"], 60)
		self.save_again({self.item: 0, self.other: 60})
		# Taken out by the shopper: saved on the desk of ERPNext 15, a line keeps a rule that has ended.
		frappe.set_user(self.shopper)
		lines = cart_sdk.get_priced_cart()["lines"]
		cart_sdk.remove_lines([line["line_id"] for line in lines if line["item_code"] == self.other])
		for _time in range(2):
			self.assertEqual(checkout.set_addresses(BILLING_ADDRESS)["summary"]["total"], 100)
		self.save_again({self.item: 100})

	def test_an_article_given_away_by_a_rule_is_ordered_for_nothing(self):
		self.make_rule(**TOO_MUCH, items=[{"item_code": self.item}])
		state = self.fill(self.item)
		self.assertEqual(state["summary"]["total"], 0)
		order = self.place(state)
		invoice = self.bill(order)
		for doc in (order, invoice):
			self.assertEqual((self.rates(doc), doc.grand_total), ({self.item: 0}, 0), doc.doctype)
		self.assertEqual((order.docstatus, invoice.status, invoice.outstanding_amount), (1, "Paid", 0))

	def test_what_is_left_of_a_discount_is_not_taken_off_another_article_nor_the_delivery(self):
		self.make_rule(**TOO_MUCH, items=[{"item_code": self.item}])
		for shipping_rule, delivery in ((None, 0), (self.rule.name, SHIPPING_AMOUNT)):
			with self.subTest(delivery=delivery):
				self.set_settings(shipping_rule=shipping_rule)
				state = self.fill(self.item, self.other)
				self.assertEqual(state["summary"]["total"], 60 + delivery)
				order = self.place(state)
				for doc in (order, self.bill(order)):
					paid = {self.item: 0, self.other: 60}
					self.assertEqual((self.rates(doc), doc.grand_total), (paid, 60 + delivery), doc.doctype)

	def test_two_rules_that_give_more_than_all_of_it_give_it_all(self):
		for priority in ("1", "2"):
			share = {
				"rate_or_discount": "Discount Percentage",
				"discount_percentage": 60,
				"priority": priority,
			}
			self.make_rule(**share, apply_multiple_pricing_rules=1, items=[{"item_code": self.item}])
		self.fill(self.item, self.other)
		self.save_again({self.item: 0, self.other: 60})

	def test_a_discount_a_colleague_types_stops_there_too(self):
		self.fill(self.item, self.other)
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart)
			given = next(row for row in cart.items if row.item_code == self.item)
			given.update({"discount_amount": 150, "rate": -50})
			cart.save()
		self.assertEqual((self.rates(cart), cart.grand_total), ({self.item: 0, self.other: 60}, 60))
		self.save_again({self.item: 0, self.other: 60})

	def test_a_reduction_a_colleague_types_as_a_line_stays(self):
		reduction = self.create_item(sale_rate=1)
		frappe.db.delete("Item Price", {"item_code": reduction})
		self.fill(self.item)
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart)
			cart.append("items", {"item_code": reduction, "qty": 1, "rate": -20})
			cart.save()
		self.assertEqual(cart.grand_total, 80)
		self.save_again({self.item: 100, reduction: -20})

	def save_again(self, rates):
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			for _time in range(3):
				cart = frappe.get_doc("Quotation", self.cart).save()
				self.assertEqual(self.rates(cart), rates)
