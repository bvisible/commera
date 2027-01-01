# //// Neoffice — added file (no upstream equivalent). Money a gateway took that never became an order.
"""A wrong amount, a second payment and a late payment: none of them may stay silent."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from commera import unplaced_payments
from commera.checkout.jobs import delete_old_draft_quotations, sync_late_gateway_payments
from commera.checkout.payment_request import on_payment_request_update
from commera.checkout.payments import resolve_checkout_payment
from commera.shop_notices import NOTICES_FIELD
from commera.tests import test_payment_hooks as hooks

SHOP_ADMIN = "zz-shop-admin@example.com"


# Borrowed by name, never bound at module level: the loader would run the whole borrowed class again.
class TestUnplacedPayments(IntegrationTestCase):
	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_paid_payment_request = hooks.TestPaymentHookIdempotency.create_paid_payment_request
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_mode_of_payment()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		hooks.remove_stripe_gateway()
		frappe.delete_doc(
			"Mode of Payment", hooks.GATEWAY, ignore_missing=True, ignore_permissions=True, force=True
		)
		frappe.db.commit()

	def setUp(self):
		StubStripeClient.reset()
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		self.addCleanup(
			hooks.set_sale_price_list,
			frappe.db.get_single_value("Commera Settings", "sale_price_list"),
		)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		sender = patch.object(frappe, "sendmail")
		self.sendmail = sender.start()
		self.addCleanup(sender.stop)

		self.enterContext(patch.object(EmailAccount, "find_outgoing", return_value=True))
		make_shop_admin()
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()
		self.payment_request = self.create_paid_payment_request(self.quotation)
		self.shopper = self.create_shopper_user(self.contact_email)

	def webhook(self, payment_request):
		"""The gateway's update comes anonymously, as Guest."""
		user = frappe.session.user
		frappe.set_user("Guest")
		try:
			on_payment_request_update(payment_request)
		finally:
			frappe.set_user(user)

	def reason_of(self, payment_request) -> str:
		return frappe.db.get_value("Gateway Payment Request", payment_request.name, unplaced_payments.FLAG)

	def shop_mails(self):
		return [
			call.kwargs
			for call in self.sendmail.call_args_list
			if SHOP_ADMIN in (call.kwargs.get("recipients") or [])
		]

	def undercharged(self):
		"""The cart now costs more than what the gateway took."""
		self.payment_request.db_set("amount", self.quotation.grand_total - 1, update_modified=False)
		self.payment_request.reload()
		return self.payment_request

	def test_a_wrong_amount_places_no_order_and_is_flagged(self):
		self.webhook(self.undercharged())

		self.assertEqual(self.submitted_sales_orders(), [])
		self.assertIn(self.quotation.name, self.reason_of(self.payment_request))
		self.assertEqual(frappe.db.get_value("Quotation", self.quotation.name, "docstatus"), 0)
		self.assertTrue(
			frappe.db.exists(
				"Comment",
				{"reference_doctype": "Gateway Payment Request", "reference_name": self.payment_request.name},
			)
		)
		self.assertEqual(len(self.shop_mails()), 1)

	def test_a_flagged_payment_is_reported_once(self):
		payment_request = self.undercharged()
		self.webhook(payment_request)
		self.webhook(frappe.get_doc("Gateway Payment Request", payment_request.name))

		self.assertEqual(len(self.shop_mails()), 1)

	def test_the_buyer_is_told_the_order_is_not_placed(self):
		self.webhook(self.undercharged())
		frappe.set_user(self.shopper)

		result = resolve_checkout_payment(self.payment_request.name)

		self.assertEqual(result["status"], "Unplaced")

	def test_a_second_payment_for_an_ordered_cart_is_flagged(self):
		self.webhook(self.payment_request)
		first = self.submitted_sales_orders()
		second = self.create_paid_payment_request(self.quotation)

		self.webhook(second)

		self.assertEqual(self.submitted_sales_orders(), first)
		self.assertIn("already ordered", self.reason_of(second))
		self.assertFalse(self.reason_of(self.payment_request))
		self.assertEqual(len(self.shop_mails()), 1)

	def test_the_replay_of_the_payment_that_placed_the_order_is_not_flagged(self):
		self.webhook(self.payment_request)
		replayed = frappe.get_doc("Gateway Payment Request", self.payment_request.name)
		replayed.ref_doctype, replayed.ref_docname = "Quotation", self.quotation.name

		self.webhook(replayed)

		self.assertFalse(self.reason_of(self.payment_request))
		self.assertEqual(self.shop_mails(), [])

	def test_the_cart_of_a_flagged_payment_is_kept(self):
		self.webhook(self.undercharged())
		frappe.db.set_value(
			"Quotation", self.quotation.name, "creation", add_to_date(now_datetime(), hours=-7)
		)

		delete_old_draft_quotations()

		self.assertTrue(frappe.db.exists("Quotation", self.quotation.name))

	def pending_for(self, days: int):
		self.payment_request.db_set(
			{"status": "Pending", "creation": add_to_date(now_datetime(), days=-days)},
			update_modified=False,
		)

	def test_a_payment_arriving_after_six_hours_is_still_ordered(self):
		self.pending_for(days=2)

		with patch.object(frappe.db, "commit"):
			sync_late_gateway_payments()

		self.assertEqual(len(self.submitted_sales_orders()), 1)

	def test_a_week_old_request_is_left_alone(self):
		self.pending_for(days=9)

		with patch.object(frappe.db, "commit"):
			sync_late_gateway_payments()

		self.assertEqual(self.submitted_sales_orders(), [])


def make_shop_admin():
	"""Who runs the shop; its notices are read at the same address, since the shop chose it."""
	frappe.db.set_single_value("Commera Settings", NOTICES_FIELD, SHOP_ADMIN)
	if not frappe.db.exists("User", SHOP_ADMIN):
		user = frappe.get_doc(
			{"doctype": "User", "email": SHOP_ADMIN, "first_name": "ZZ Shop Admin", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		user.add_roles("Commera Admin")
