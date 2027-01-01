# //// Neoffice — added file (no upstream equivalent): the discounts are ERPNext's rules and coupons here.
"""A discount other buyers used up is refused before a payment opens: the gateway would take money for an order
the shop then refuses to place, and the merchant would have to pay it back."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.tests import IntegrationTestCase

from commera.checkout import review
from commera.checkout.quotation import get_cart_quotation
from commera.commera_payment_gateways.doctype.gateway_payment_request import (
	test_gateway_payment_request as gateways,
)
from commera.discounts.allocations import get_allocations
from commera.discounts.codes import add_code, generate_codes
from commera.discounts.usage import DiscountLimitError, check_discount_capacity
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout
from commera.tests import (
	shop_discounts,
	test_discount_codes,
	test_plugin_events,
	test_sdk_checkout,
)
from commera.tests.test_admin_fulfilment import record_queries

COUNTERS = ('"tabpricing rule"', '"tabcoupon code"', '"tabcommera discount use"')


class TestDiscountLimitsBeforePayment(IntegrationTestCase):  # role-check: ok its own shopper pays
	create_shopper = test_sdk_checkout.TestSdkCheckout.create_shopper
	create_item = test_sdk_checkout.TestSdkCheckout.create_item
	fill_cart = test_sdk_checkout.TestSdkCheckout.fill_cart
	list_item = test_plugin_events.TestPluginEvents.list_item
	create_discount = test_discount_codes.DiscountCodeTestCase.create_discount

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.currency = frappe.db.get_value("Price List", cls.sale_price_list, "currency")
		test_sdk_checkout.ensure_fiscal_year()

	def setUp(self):
		test_sdk_checkout.TestSdkCheckout.setUp(self)
		StubStripeClient.reset()
		gateways.configure_stripe_gateway()
		self.addCleanup(gateways.remove_stripe_gateway)
		shop_discounts.switch_off_automatic()

	def discounted_cart(self, code_kind: str | None = None, **limits) -> tuple[str, str | None]:
		"""A shopper's cart priced with 10 off: (the discount, the code typed)."""
		frappe.set_user("Administrator")
		discount = self.create_discount(amount=10, method="Code" if code_kind else "Automatic", **limits)
		code = None
		if code_kind == "single use":
			code = generate_codes(discount, 1)[0]
		elif code_kind:
			code = add_code(discount, f"zz{frappe.generate_hash(length=8)}")
		self.fill_cart(self.create_shopper())
		checkout.set_addresses(test_sdk_checkout.BILLING_ADDRESS)
		if code:
			cart_sdk.add_discount_code(code)
		self.assertEqual([row["discount"] for row in get_allocations(get_cart_quotation())], [discount])
		return discount, code

	def spend(self, discount: str, code: str | None, counter: str):
		"""What another buyer's order leaves behind."""
		if counter == "code":
			frappe.db.set_value("Coupon Code", {"coupon_code": code}, {"used": 1, "maximum_use": 1})
		elif counter == "customer":
			cart = get_cart_quotation()
			frappe.get_doc(
				{
					"doctype": "Commera Discount Use",
					"name": f"ZZ-USE-{frappe.generate_hash(length=8)}",
					"discount": discount,
					"code": code,
					"amount": 10,
					"customer": cart.party_name,
				}
			).db_insert()
		else:
			shop_discounts.set_counters(discount, **{counter: 1 if counter == "times_used" else 10})

	def test_every_limit_is_read_again_and_no_counter_is_locked(self):
		"""The placement locks them (record_discount_uses); a buyer reading the payment page must not wait for it."""
		cases = {
			"total uses": ({"usage_limit": 1}, None, "times_used", "used up"),
			"budget": ({"budget": 10}, None, "discount_given", "out of budget"),
			"one per customer": ({"once_per_customer": 1}, None, "customer", "already used"),
			"code spent at the till": ({}, "shared", "code", "used up"),
			"single-use code": ({}, "single use", "code", "single-use code"),
		}
		for limit, (fields, code_kind, counter, refusal) in cases.items():
			with self.subTest(limit):
				discount, code = self.discounted_cart(code_kind, **fields)
				self.addCleanup(shop_discounts.switch_off, discount)
				quotation = get_cart_quotation()

				queries = record_queries(
					lambda cart=quotation: check_discount_capacity(cart, for_update=False)
				)
				read = [query for query in queries if any(table in query for table in COUNTERS)]
				self.assertTrue(read)
				self.assertEqual([query for query in read if "for update" in query], [])

				self.spend(discount, code, counter)
				with self.assertRaisesRegex(DiscountLimitError, refusal):
					check_discount_capacity(quotation, for_update=False)
				shop_discounts.switch_off(discount)

	def test_no_payment_opens_for_a_discount_spent_after_the_cart_was_priced(self):
		discount, _code = self.discounted_cart(usage_limit=1)
		cart = get_cart_quotation().name

		def another_order_takes_it(quotation):
			self.spend(discount, None, "times_used")

		with (
			patch.object(review, "validate_cart_hooks", side_effect=another_order_takes_it),
			self.assertRaisesRegex(DiscountLimitError, "used up"),
		):
			checkout.start_payment(gateways.GATEWAY)

		self.assertFalse(frappe.db.exists("Gateway Payment Request", {"ref_docname": cart}))
