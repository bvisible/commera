# //// Neoffice — added file (no upstream equivalent). Money paths an independent review found open.
"""A gift card, points or a code priced two carts at once; a refund the shop never heard of; a payment taken
back after its gift card was sent; points held by a closed order."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.payment_request import on_payment_request_update
from commera.checkout.placement import place_order  # //// Neoffice — moved by upstream
from commera.commera_loyalty import ledger, points
from commera.commera_payment_gateways import connectors
from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
	GATEWAY,
	configure_stripe_gateway,
	remove_stripe_gateway,
)
from commera.tests import test_coupon_migration as codes
from commera.tests import test_gift_card_sales as sales
from commera.tests import test_gift_cards as cards
from commera.tests import test_loyalty_points as loyalty
from commera.tests import test_payment_hooks as hooks
from commera.tests import test_swiss_payments as swiss
from commera.unplaced_payments import FLAG
from commera.webshop_catalog import coupons


class PaidCarts:
	"""Carts priced first and paid after, one by one, as two webhooks arrive."""

	create_paid_payment_request = hooks.TestPaymentHookIdempotency.create_paid_payment_request
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_mode_of_payment()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		remove_stripe_gateway()
		frappe.delete_doc(
			"Mode of Payment", GATEWAY, ignore_missing=True, ignore_permissions=True, force=True
		)
		frappe.db.commit()

	def setUp(self):
		StubStripeClient.reset()
		super().setUp()
		swiss.ensure_bank_account()

	def priced_with(self, quotation, **values):
		frappe.set_user(cards.make_staff())  # setUp restores the user
		quotation = frappe.get_doc("Quotation", quotation.name)
		quotation.update(values)
		quotation.save()
		return quotation

	def pay(self, quotation):
		request = self.create_paid_payment_request(quotation)
		frappe.set_user("Guest")
		on_payment_request_update(request)
		frappe.set_user("Administrator")
		request.reload()
		return request


class TestOneCardTwoCarts(PaidCarts, cards.GiftCardCartCase):
	def test_a_card_spent_by_another_cart_leaves_the_paid_cart_unplaced(self):
		card = cards.make_card(30)
		first = self.priced_with(self.quotation, custom_gift_card=card.name)
		second = self.priced_with(self.create_cart_quotation(), custom_gift_card=card.name)

		self.assertFalse(self.pay(first).get(FLAG))
		late = self.pay(second)

		self.assertEqual(len(self.submitted_sales_orders(first.name)), 1)
		self.assertEqual(self.submitted_sales_orders(second.name), [])
		self.assertIn("gift card", late.get(FLAG))
		self.assertEqual(flt(frappe.db.get_value("Coupon Code", card.name, ledger.BALANCE), 2), 0)


class TestOneBalanceTwoCarts(PaidCarts, loyalty.PointsCase):
	def test_points_spent_by_another_cart_leave_the_paid_cart_unplaced(self):
		first = self.priced_with(self.quotation, custom_loyalty_points=400)
		second = self.priced_with(self.create_cart_quotation(), custom_loyalty_points=400)

		self.assertFalse(self.pay(first).get(FLAG))
		left = loyalty.balance_of(self.customer)  # 100 kept, and what the first sale earned
		late = self.pay(second)

		self.assertEqual(self.submitted_sales_orders(second.name), [])
		self.assertIn("points", late.get(FLAG))
		self.assertEqual(loyalty.balance_of(self.customer), left)


class TestPointsOfAClosedOrder(loyalty.PointsCase):
	place = loyalty.TestPointsOnTheOrder.place

	def test_a_closed_order_gives_its_points_back_and_takes_them_again_when_reopened(self):
		order = self.place(200)
		self.assertEqual(loyalty.balance_of(self.customer), 300)

		order.update_status("Closed")
		self.assertEqual(loyalty.balance_of(self.customer), 500)

		order.reload()
		order.update_status("Draft")
		self.assertEqual(loyalty.balance_of(self.customer), 300)


class TestPointsTypedByHand(loyalty.PointsCase):
	shopper = loyalty.TestPointsOnTheCart.shopper
	shopping_cart = loyalty.TestPointsOnTheCart.shopping_cart

	def test_points_between_two_tens_are_taken_by_ten(self):
		cart = self.shopping_cart(self.shopper())
		points.set_cart_points(cart, 207)
		self.assertEqual(cart.custom_loyalty_points, 200)


class TestAPaymentTakenBack(sales.GiftCardSaleCase):
	def test_cancelling_the_payment_voids_the_cards_until_the_sale_is_paid_again(self):
		invoice = self.sell()
		entry = self.pay(invoice)

		frappe.set_user("Administrator")
		entry.cancel()
		self.assertEqual(self.balances(invoice), [0])

		invoice.reload()
		self.pay(invoice)
		self.assertEqual(self.balances(invoice), [100])
		self.assertEqual(len(self.cards(invoice)), 1)

	def test_a_payment_whose_card_was_used_stays(self):
		invoice = self.sell()
		entry = self.pay(invoice)
		ledger.spend(self.cards(invoice)[0].name, 10, "ZZ-ORDER")

		frappe.set_user("Administrator")
		with self.assertRaisesRegex(frappe.ValidationError, "already been used"):
			entry.cancel()


class TestOneCounterForACode(codes.CouponMigrationCase):
	def test_a_code_used_up_at_the_till_is_refused_online(self):
		coupon = codes.make_coupon("ZZLAST", maximum_use=1)
		self.migrate()
		frappe.db.set_value("Coupon Code", coupon.name, "used", 1)  # the till took the last use
		cart = frappe.get_doc(
			{
				"doctype": "Commera Cart",
				"cart_key": frappe.generate_hash(length=20),
				"lines": [{"item_code": self.item_code, "qty": 1, "selected": 1}],
			}
		)

		self.assertTrue(coupons.refuse_used_up_code(None, "ZZLAST"))
		with self.assertRaisesRegex(frappe.ValidationError, "used up"):
			cart.add_discount_code("zzlast")

	def test_a_use_online_counts_on_the_tills_coupon(self):
		coupon = codes.make_coupon("ZZCOUNT", maximum_use=3)
		self.migrate()
		frappe.set_user(cards.make_staff())  # setUp restores the user
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.custom_discount_codes = "ZZCOUNT"
		quotation.save()
		frappe.set_user("Guest")

		place_order(quotation, COD_PAYMENT_MODE)

		self.assertEqual(frappe.db.get_value("Coupon Code", coupon.name, "used"), 1)


class TestAStartThatFails(swiss.SwissGatewayCase):
	def setUp(self):
		super().setUp()
		self.enable_gateway("payrexx")

	def test_the_reason_a_payment_could_not_start_survives_the_rollback(self):
		self.driver.next_action = ("redirect_to_url", {})  # the provider answers no address

		with patch.object(frappe, "log_error") as logged, self.assertRaises(frappe.ValidationError):
			self.make_quotation_and_request()

		reason = next(
			call
			for call in logged.call_args_list
			if call.kwargs.get("title") == "Payment could not be started"
		)
		self.assertTrue(reason.kwargs.get("defer_insert"))

	def test_a_payment_refunded_before_the_shop_heard_places_no_order(self):
		quotation, request = self.make_quotation_and_request()
		frappe.db.set_value("Payment Intent", request.order_ref, "status", "refunded")

		request.sync_status()

		self.assertEqual(request.status, "Cancelled")
		self.assertEqual(self.submitted_sales_orders(quotation.name), [])


class TestPaymentMethodsOfEveryWorker(IntegrationTestCase):
	def test_the_list_is_kept_where_every_worker_reads_and_clears_it(self):
		# //// Neoffice — upstream caches the list in `_get_enabled_payment_modes`, under the override check.
		kept = "commera.commera_payment_gateways.connectors._get_enabled_payment_modes"
		connectors.clear_available_payment_modes()

		connectors.get_available_payment_modes()
		self.assertTrue(frappe.cache.get_keys(kept))

		connectors.clear_available_payment_modes()
		self.assertFalse(frappe.cache.get_keys(kept))
