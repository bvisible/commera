# //// Neoffice — added file (no upstream equivalent)
"""What costs 0.00 in a cart, and what does not."""

import frappe

from commera.core import COD_PAYMENT_MODE
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout
from commera.tests import ignore_erp_rule_options
from commera.tests.test_checkout_charges import ShippingRuleTestCase
from commera.tests.test_sdk_checkout import BILLING_ADDRESS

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

	def save_again(self, rates):
		frappe.set_user("Administrator")
		for _time in range(3):
			cart = frappe.get_doc("Quotation", self.cart).save()
			self.assertEqual(self.rates(cart), rates)
