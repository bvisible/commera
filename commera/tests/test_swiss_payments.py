# //// Neoffice — added file (no upstream equivalent). The Swiss gateways (Payrexx, Wallee, TWINT) of the
# //// payments app, plugged into Commera's checkout.
"""The Swiss gateways: Payment Intents of the payments app behind Commera's Gateway Payment Request.

The provider is stubbed at the driver, so the whole path runs for real: intent, events, the request, the order.
"""

import unittest
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import frappe
import redis
import requests
from bwh_payments_core.contract import PaymentGatewayBase
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime
from frappe.utils.data import flt, getdate
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.checkout_state import fix_payment_schedule_dates  # //// Neoffice — moved by upstream
from commera.commera_payment_gateways.connectors import get_connector_class, get_connector_doctypes
from commera.commera_swiss_payments.bridge import get_paid_after_closing
from commera.jobs import sweep_payment_request, sync_pending_gateway_payments
from commera.localization.routing import localize_request
from commera.shop_themes.doctype.shop_theme.shop_theme import get_theme_context, render_theme_context
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import seed_default_routes
from commera.storefront_cache import _flush_pending_commit_bumps
from commera.tests import test_payment_hooks as hooks

SWISS_GATEWAYS = {
	"Payrexx Gateway Settings": "Payrexx",
	"Wallee Gateway Settings": "Wallee",
	"Twint Gateway Settings": "TWINT",
}
PROVIDERS = {
	"payrexx_web": ("zz_payrexx_web", "payments.drivers.payrexx.web_driver.PayrexxWebDriver"),
	"wallee_web": ("zz_wallee_web", "payments.drivers.wallee.web_driver.WalleeWebDriver"),
	"twint_web": ("zz_twint_web", "payments.drivers.twint.web_driver.TwintWebDriver"),
}
QR_PAYLOAD = {"qr_svg": "<svg>zz</svg>", "pairing_token": "12345"}


class StubDriver:
	"""Stands for the provider: every intent is opened, and each read answers ``status``."""

	def __init__(self):
		self.status = "requires_action"
		self.error_code = None
		self.next_action = None
		self.requests = []
		self.refunds = []

	def create_intent(self, request):
		from payments.drivers.base import DriverResponse

		self.requests.append(request)
		action_type, payload = self.next_action or (
			"redirect_to_url",
			{"url": f"https://pay.example.test/{request.intent_name}"},
		)
		return DriverResponse(
			status="requires_action",
			provider_intent_id=f"stub-{request.intent_name}",
			next_action_type=action_type,
			next_action_payload=payload,
		)

	def get_status(self, provider_intent_id, **kwargs):
		from payments.drivers.base import DriverResponse

		return DriverResponse(
			status=self.status, provider_intent_id=provider_intent_id, error_code=self.error_code
		)

	def refund(self, provider_intent_id, amount=None):
		from payments.drivers.base import DriverResponse

		self.refunds.append((provider_intent_id, amount))
		return DriverResponse(status="refunded", provider_intent_id=provider_intent_id)


class TestSwissGatewayRegistry(IntegrationTestCase):
	def test_the_three_swiss_gateways_are_offered_as_connectors(self):
		offered = get_connector_doctypes()
		for settings_doctype, label in SWISS_GATEWAYS.items():
			self.assertIn(settings_doctype, offered)
			connector = get_connector_class(settings_doctype)
			self.assertTrue(issubclass(connector, PaymentGatewayBase))
			self.assertEqual(connector.label, label)

	def test_twint_charges_francs_only(self):
		self.assertEqual(frappe.get_single("Twint Gateway Settings").supported_currencies(), ("CHF",))


class SwissGatewayCase(IntegrationTestCase):
	"""A site with payments, a test provider per channel and the gateways switched on."""

	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders
	submitted_sales_invoices = hooks.TestPaymentHookIdempotency.submitted_sales_invoices
	submitted_payment_entries = hooks.TestPaymentHookIdempotency.submitted_payment_entries

	@classmethod
	def setUpClass(cls):
		if "payments" not in frappe.get_installed_apps():
			raise unittest.SkipTest("the payments app is not installed")
		super().setUpClass()
		frappe.clear_cache()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	def setUp(self):
		# A settled intent commits (payments): kept inside the test's transaction.
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		self.driver = StubDriver()
		for target in ("payments.api.intent.resolve_driver", "payments.drivers.registry.resolve_driver"):
			patcher = patch(target, return_value=self.driver)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		self.addCleanup(
			hooks.set_sale_price_list, frappe.db.get_single_value("Commera Settings", "sale_price_list")
		)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		self.configure_providers()
		ensure_bank_account()

	def configure_providers(self):
		for channel, (provider, driver_class) in PROVIDERS.items():
			if not frappe.db.exists("Payment Provider", provider):
				frappe.get_doc(
					{
						"doctype": "Payment Provider",
						"provider_name": provider,
						"display_label": provider,
						"enabled": 1,
						"mode": "test",
						"driver_class": driver_class,
					}
				).insert(ignore_permissions=True)
			if not frappe.db.exists("Provider Channel Settings", f"{provider}-{channel}"):
				frappe.get_doc(
					{
						"doctype": "Provider Channel Settings",
						"provider": provider,
						"channel": channel,
						"enabled": 1,
					}
				).insert(ignore_permissions=True)

	def enable_gateway(self, slug: str):
		from commera.api.admin.payments import save_payment_integration

		save_payment_integration(slug, 1, {})

	def make_quotation_and_request(self, gateway: str = "Payrexx"):
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		quotation = self.create_cart_quotation()
		frappe.set_user("Guest")  # a shopper who is not signed in opens the checkout
		request = frappe.get_doc(
			{
				"doctype": "Gateway Payment Request",
				"gateway": gateway,
				"amount": quotation.grand_total,
				"currency_code": quotation.currency,
				"company": quotation.company,
				"ref_doctype": "Quotation",
				"ref_docname": quotation.name,
				"customer_ref": quotation.party_name,
				"customer_email": self.contact_email,
			}
		).insert(ignore_permissions=True)
		frappe.set_user("Administrator")
		return quotation, request

	def settle(self, request, status: str = "succeeded"):
		intent = frappe.get_doc("Payment Intent", request.order_ref)
		user = frappe.session.user
		frappe.set_user("Guest")  # the provider's webhook comes anonymously
		try:
			intent.transition_to(status, event_source="webhook")
		finally:
			frappe.set_user(user)
		request.reload()
		return intent


def ensure_bank_account():
	"""The demo chart has no bank account yet; a clearing account is placed beside one."""
	company = hooks.COMPANY
	if frappe.db.exists("Account", {"company": company, "account_type": "Bank", "is_group": 0}):
		return
	parent = frappe.db.get_value("Account", {"company": company, "account_type": "Bank", "is_group": 1})
	frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": "ZZ Test Bank",
			"account_number": "1020",
			"parent_account": parent,
			"company": company,
			"account_type": "Bank",
			"is_group": 0,
		}
	).insert(ignore_permissions=True)


class TestSwissGatewayPayments(SwissGatewayCase):
	def setUp(self):
		super().setUp()
		self.enable_gateway("payrexx")

	def test_enabling_a_gateway_books_it_on_its_own_clearing_account(self):
		rows = frappe.get_doc("Mode of Payment", "Payrexx").accounts
		account = next(row.default_account for row in rows if row.company == hooks.COMPANY)
		self.assertEqual(frappe.db.get_value("Account", account, "account_name"), "Payrexx clearing account")

	def test_a_checkout_opens_a_payment_intent_and_sends_the_buyer_to_the_provider(self):
		_quotation, request = self.make_quotation_and_request()

		intent = frappe.get_doc("Payment Intent", request.order_ref)
		self.assertEqual(
			(intent.reference_doctype, intent.reference_name), ("Gateway Payment Request", request.name)
		)
		self.assertEqual((intent.amount, intent.currency), (round(flt(request.amount) * 100), hooks.CURRENCY))
		self.assertEqual(intent.channel, "payrexx_web")
		self.assertEqual(request.order_url, f"https://pay.example.test/{intent.name}")
		self.assertEqual(request.status, "Pending")

	def test_a_paid_intent_places_the_order_once_and_books_it_on_the_clearing_account(self):
		quotation, request = self.make_quotation_and_request()

		self.settle(request)
		self.assertEqual(request.status, "Paid")
		request.sync_status()

		orders = self.submitted_sales_orders(quotation.name)
		self.assertEqual(len(orders), 1)
		self.assertEqual((request.ref_doctype, request.ref_docname), ("Sales Order", orders[0]))
		invoices = self.submitted_sales_invoices(orders[0])
		entries = self.submitted_payment_entries(invoices[0])
		self.assertEqual(len(entries), 1)
		paid_to = frappe.db.get_value("Payment Entry", entries[0], "paid_to")
		self.assertEqual(frappe.db.get_value("Account", paid_to, "account_name"), "Payrexx clearing account")

	def test_a_second_card_after_a_refused_one_places_the_order(self):
		"""The provider's page stays open after a refusal, and the request it closed here is asked about no more."""
		quotation, request = self.make_quotation_and_request()
		self.settle(request, "failed")
		self.assertEqual(request.status, "Not Paid")

		self.settle(request)

		[order] = self.submitted_sales_orders(quotation.name)
		self.assertEqual((request.status, request.ref_docname), ("Paid", order))

	def test_the_sweep_finds_a_payment_whose_job_never_ran(self):
		quotation, request = self.make_quotation_and_request()
		self.settle(request, "failed")
		with patch("commera.commera_swiss_payments.bridge.sync_request"):
			self.settle(request)
		self.assertEqual(request.status, "Not Paid")
		request.db_set("creation", add_to_date(now_datetime(), hours=-1), update_modified=False)

		# The other requests of the site are not this test's.
		with patch("commera.jobs.sweep_payment_request") as sweep:
			sync_pending_gateway_payments()
		self.assertIn(call(request.name, "take_late_payment"), sweep.call_args_list)
		sweep_payment_request(request.name, "take_late_payment")

		self.assertEqual(len(self.submitted_sales_orders(quotation.name)), 1)
		self.assertNotIn(request.name, get_paid_after_closing([">", "2020-01-01"]))

	def test_a_paid_cart_with_payment_terms_places_the_order(self):
		# A site with default terms of payment dates them on the cart: the order is still placed once paid.
		if not frappe.db.exists("Payment Terms Template", "ZZ Net 30"):
			frappe.get_doc(
				{
					"doctype": "Payment Terms Template",
					"template_name": "ZZ Net 30",
					"terms": [
						{
							"invoice_portion": 100,
							"credit_days": 30,
							"due_date_based_on": "Day(s) after invoice date",
						}
					],
				}
			).insert(ignore_permissions=True)
		frappe.db.set_value("Company", hooks.COMPANY, "payment_terms", "ZZ Net 30")
		quotation, request = self.make_quotation_and_request()
		self.assertEqual(quotation.payment_terms_template, "ZZ Net 30")

		self.settle(request)

		self.assertEqual(request.status, "Paid")
		self.assertEqual(len(self.submitted_sales_orders(quotation.name)), 1)

	def test_due_dates_written_as_text_are_read_as_dates(self):
		# An order mapped from its cart can hold the date as text.
		order = frappe._dict(
			payment_schedule=[frappe._dict(due_date="2020-01-01"), frappe._dict(due_date="2999-01-01")]
		)

		fix_payment_schedule_dates(order)

		self.assertEqual(order.payment_schedule[0].due_date, getdate())
		self.assertEqual(getdate(order.payment_schedule[1].due_date), getdate("2999-01-01"))

	def test_a_paid_cart_whose_order_fails_stays_paid_and_is_told_to_the_shop(self):
		quotation, request = self.make_quotation_and_request()

		with (
			patch("commera.checkout.payments._make_sales_order", side_effect=TypeError("broken order")),
			patch("commera.unplaced_payments.tell_the_shop") as tell_the_shop,
		):
			self.settle(request)

		self.assertEqual(request.status, "Paid")
		self.assertIn("broken order", request.get("custom_unplaced_reason") or "")
		self.assertEqual(frappe.db.get_value("Quotation", quotation.name, "docstatus"), 0)
		self.assertEqual(self.submitted_sales_orders(quotation.name), [])
		tell_the_shop.assert_called_once()

	def test_an_order_that_is_undone_leaves_nothing_to_send(self):
		frappe.flags.enable_storefront_cache_in_test = True
		self.addCleanup(frappe.flags.pop, "enable_storefront_cache_in_test", None)
		frappe.get_doc(
			{
				"doctype": "Webhook",
				"__newname": "zz-commera-order-hook",
				"webhook_doctype": "Sales Order",
				"webhook_docevent": "on_submit",
				"request_url": "https://example.invalid/order",
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.cache.delete_value, "webhooks")

		def queued_before():
			pass

		frappe.db.after_commit.add(queued_before)
		callbacks = frappe.db.after_commit._functions

		# Flagged for good, or left to be read again: whoever catches it commits what is still queued.
		for error in (TypeError, redis.exceptions.ConnectionError):
			with self.subTest(error.__name__):
				_quotation, request = self.make_quotation_and_request()
				undone = []

				def fail_after_the_order(sales_order, *args, error=error, undone=undone, **kwargs):
					undone.append(sales_order.name)
					raise error("late failure")

				# Nothing commits in a test: what earlier ones queued, under the same order names, is dropped.
				callbacks.clear()
				callbacks.append(queued_before)
				frappe.local._realtime_log = []
				frappe.local._webhook_queue = []
				frappe.local._commera_sf_hooks_registered = False
				with (
					patch("commera.checkout.payments.create_sales_invoice", side_effect=fail_after_the_order),
					patch("commera.unplaced_payments.tell_the_shop"),
					suppress(redis.exceptions.ConnectionError),
				):
					self.settle(request)

				webhooks = [queued.doc.name for queued in getattr(frappe.local, "_webhook_queue", None) or []]
				self.assertNotIn(undone[0], webhooks)
				left = repr(getattr(frappe.local, "_realtime_log", [])) + repr(list(callbacks))
				self.assertNotIn(undone[0], left)
				self.assertIn(queued_before, callbacks)
				self.assertEqual(
					frappe.local._commera_sf_hooks_registered, _flush_pending_commit_bumps in callbacks
				)

	def test_an_error_that_passes_leaves_the_payment_to_be_read_again(self):
		for error in (frappe.TimestampMismatchError, redis.exceptions.ConnectionError, requests.Timeout):
			with self.subTest(error.__name__):
				_quotation, request = self.make_quotation_and_request()
				with (
					patch("commera.checkout.payments._make_sales_order", side_effect=error("for a moment")),
					patch("commera.unplaced_payments.tell_the_shop") as tell_the_shop,
					self.assertRaises(error),
				):
					self.settle(request)

				request.reload()
				self.assertFalse(request.get("custom_unplaced_reason"))
				tell_the_shop.assert_not_called()

	def test_the_buyer_coming_back_reads_the_provider_and_places_the_order(self):
		quotation, request = self.make_quotation_and_request()
		self.driver.status = "succeeded"

		request.sync_status()

		request.reload()
		self.assertEqual(request.status, "Paid")
		self.assertEqual(len(self.submitted_sales_orders(quotation.name)), 1)

	def test_a_provider_that_cannot_be_read_leaves_the_payment_pending(self):
		_quotation, request = self.make_quotation_and_request()
		self.driver.status, self.driver.error_code = "failed", "transport_error"

		request.sync_status()

		request.reload()
		self.assertEqual(request.status, "Pending")
		self.assertEqual(
			frappe.db.get_value("Payment Intent", request.order_ref, "status"), "requires_action"
		)

	def test_a_refused_payment_releases_the_cart(self):
		_quotation, request = self.make_quotation_and_request()

		self.settle(request, "failed")

		self.assertEqual(request.status, "Not Paid")

	def test_a_refund_goes_back_through_the_payment_intent(self):
		_quotation, request = self.make_quotation_and_request()
		self.settle(request)

		request.refund(flt(request.amount))

		self.assertEqual(
			self.driver.refunds, [(f"stub-{request.order_ref}", round(flt(request.amount) * 100))]
		)
		self.assertEqual(frappe.db.get_value("Payment Intent", request.order_ref, "status"), "refunded")
		self.assertEqual(
			frappe.db.get_value("Gateway Refund", {"payment_request": request.name}, "status"), "Processed"
		)

	# //// Neoffice — money the provider sends back by itself is told to the shop and booked without a second ask.
	def test_money_sent_back_at_the_provider_is_told_to_the_shop(self):
		quotation, request = self.make_quotation_and_request()
		intent = self.settle(request)
		(order,) = self.submitted_sales_orders(quotation.name)

		with patch("commera.commera_swiss_payments.bridge.send_to_the_shop") as send_to_the_shop:
			intent.transition_to("refunded", event_source="webhook")

		self.assertEqual(self.driver.refunds, [])
		send_to_the_shop.assert_called_once()
		self.assertIn(order, send_to_the_shop.call_args.args[0])
		self.assertIn("sent money back", " ".join(self.comments_on("Sales Order", order)))

	def test_a_refund_made_at_the_provider_is_booked_without_asking_again(self):
		_quotation, request = self.make_quotation_and_request()
		intent = self.settle(request)
		with patch("commera.commera_swiss_payments.bridge.send_to_the_shop"):
			intent.transition_to("refunded", event_source="webhook")

		request.refund(flt(request.amount))

		self.assertEqual(self.driver.refunds, [])
		self.assertEqual(
			frappe.db.get_value("Gateway Refund", {"payment_request": request.name}, "status"), "Processed"
		)

	def test_a_refund_of_ours_tells_nobody(self):
		_quotation, request = self.make_quotation_and_request()
		self.settle(request)

		with patch("commera.commera_swiss_payments.bridge.send_to_the_shop") as send_to_the_shop:
			request.refund(flt(request.amount))

		send_to_the_shop.assert_not_called()

	def comments_on(self, doctype: str, name: str) -> list[str]:
		filters = {"reference_doctype": doctype, "reference_name": name, "comment_type": "Info"}
		return frappe.get_all("Comment", filters=filters, pluck="content")

	def test_the_payments_reconciliation_leaves_the_checkout_to_commera(self):
		from payments.api.reconciliation import reconcile_payment_intent

		_quotation, request = self.make_quotation_and_request()
		self.settle(request)
		intent = frappe.get_doc("Payment Intent", request.order_ref)
		intent.db_set("metadata_json", None, update_modified=False)
		frappe.db.delete("Error Log", {"method": "reconcile_payment_intent unsupported reference"})

		result = reconcile_payment_intent(intent.name, commit=False)

		self.assertEqual(result["action"], "skipped_gateway_payment_request")
		self.assertFalse(
			frappe.db.exists("Error Log", {"method": "reconcile_payment_intent unsupported reference"})
		)

	def test_the_payrexx_return_page_sends_a_shop_payment_to_the_order_confirmation(self):
		from commera.commera_swiss_payments.return_page import ReturnPageRenderer

		_quotation, request = self.make_quotation_and_request()
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.form_dict = frappe._dict(payment_intent=request.order_ref)
		renderer = ReturnPageRenderer("payrexx/success")

		self.assertIn(
			"commera.commera_swiss_payments.return_page.ReturnPageRenderer",
			frappe.get_hooks("page_renderer"),
		)
		self.assertTrue(renderer.can_render())
		with self.assertRaises(frappe.Redirect):
			renderer.render()
		self.assertTrue(
			frappe.flags.redirect_location.endswith(
				f"/account/orders/confirmation?reference_id={request.order_ref}"
			)
		)

	def test_the_payrexx_return_page_leaves_other_payments_to_the_payments_app(self):
		from commera.commera_swiss_payments.return_page import ReturnPageRenderer

		todo = frappe.get_doc({"doctype": "ToDo", "description": "another payment"}).insert()
		intent = frappe.get_doc(
			{
				"doctype": "Payment Intent",
				"provider": PROVIDERS["payrexx_web"][0],
				"channel": "payrexx_web",
				"amount": 100,
				"currency": "CHF",
				"reference_doctype": "ToDo",
				"reference_name": todo.name,
			}
		).insert(ignore_permissions=True)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.form_dict = frappe._dict(payment_intent=intent.name)

		self.assertFalse(ReturnPageRenderer("payrexx/success").can_render())


class TestSwissWalleeReturn(SwissGatewayCase):
	def test_wallee_sends_the_buyer_back_to_the_order_confirmation(self):
		self.enable_gateway("wallee")

		_quotation, request = self.make_quotation_and_request("Wallee")

		metadata = self.driver.requests[-1].metadata
		self.assertTrue(
			metadata["success_url"].endswith(f"/account/orders/confirmation?reference_id={request.name}")
		)
		self.assertTrue(metadata["failed_url"].endswith("/cart/checkout"))


class TestSwissTwintCheckout(SwissGatewayCase):
	def setUp(self):
		super().setUp()
		self.driver.next_action = ("display_qr_payload", QR_PAYLOAD)
		self.enable_gateway("twint")

	def test_a_twint_payment_is_paid_on_our_qr_page(self):
		_quotation, request = self.make_quotation_and_request("TWINT")

		self.assertTrue(request.order_url.endswith(f"/twint-pay?reference_id={request.name}"))

	def test_the_payment_session_says_to_show_a_qr_code(self):
		from commera.commera_swiss_payments.actions import get_payment_action

		quotation, _request = self.make_quotation_and_request("TWINT")

		self.assertEqual(get_payment_action(quotation.name), {"action": "qr", **QR_PAYLOAD})

	def test_the_qr_page_shows_the_payment_to_its_buyer_only(self):
		from commera.commera_swiss_payments.twint_page import get_page_data

		_quotation, request = self.make_quotation_and_request("TWINT")
		shopper = hooks.TestPaymentHookIdempotency.create_shopper_user(self, self.contact_email)
		frappe.set_user(shopper)

		data = get_page_data(request.name)

		self.assertEqual(data["qr_svg"], QR_PAYLOAD["qr_svg"])
		self.assertEqual(data["pairing_token"], QR_PAYLOAD["pairing_token"])
		self.assertEqual(data["intent_name"], request.order_ref)
		self.assertTrue(data["access_token"])
		self.assertEqual(flt(data["amount"]), flt(request.amount))
		self.assertTrue(data["confirmation_url"].endswith(f"reference_id={request.name}"))

		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			get_page_data(request.name)

	def test_the_sdk_session_of_a_payment_carries_the_action(self):
		from commera.sdk import checkout

		quotation, request = self.make_quotation_and_request("TWINT")
		with (
			patch.object(checkout, "get_checkout_quotation", return_value=quotation),
			patch.object(checkout, "cart_needs_refresh", return_value=False),
			patch.object(checkout, "open_checkout", return_value={"order_url": request.order_url}),
		):
			session = checkout.start_payment("TWINT")

		self.assertEqual(session["redirect_url"], request.order_url)
		self.assertEqual(session["action"], "qr")
		self.assertEqual(session["pairing_token"], QR_PAYLOAD["pairing_token"])

	def open_twint_page(self, reference_id: str, user: str) -> str:
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		query = {"reference_id": reference_id}
		frappe.local.request = Request(EnvironBuilder(path="/twint-pay", query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user(user)
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		seed_default_routes()
		with render_theme_context(get_theme_context("Commera Standard")):
			return get_response_content("twint-pay")

	def test_the_twint_page_draws_the_qr_code_for_its_buyer(self):
		_quotation, request = self.make_quotation_and_request("TWINT")
		shopper = hooks.TestPaymentHookIdempotency.create_shopper_user(self, self.contact_email)

		html = self.open_twint_page(request.name, shopper)

		self.assertIn(QR_PAYLOAD["qr_svg"], html)
		self.assertIn(QR_PAYLOAD["pairing_token"], html)
		self.assertIn(f"reference_id={request.name}", html)
		# The amount is written like every price of the shop, currency included, whatever the desk hides.
		from commera.sdk.format import money

		price = money(request.amount, request.currency_code)
		self.assertIn(f'<p class="tabular text-3xl">{price}</p>', html)

	def test_the_twint_page_shows_a_stranger_nothing(self):
		_quotation, request = self.make_quotation_and_request("TWINT")
		stranger = hooks.TestPaymentHookIdempotency.create_shopper_user(self, "zz-stranger@example.com")

		html = self.open_twint_page(request.name, stranger)

		self.assertNotIn(QR_PAYLOAD["qr_svg"], html)
		self.assertNotIn(QR_PAYLOAD["pairing_token"], html)

	def test_the_qr_page_is_for_twint_payments_only(self):
		from commera.commera_swiss_payments.twint_page import get_page_data

		self.driver.next_action = None
		self.enable_gateway("payrexx")
		_quotation, request = self.make_quotation_and_request("Payrexx")

		with self.assertRaises(frappe.DoesNotExistError):
			get_page_data(request.name)


class TestSwissRedirectAction(SwissGatewayCase):
	def test_a_hosted_page_is_a_redirect(self):
		from commera.commera_swiss_payments.actions import get_payment_action

		self.enable_gateway("payrexx")
		quotation, _request = self.make_quotation_and_request("Payrexx")

		self.assertEqual(
			get_payment_action(quotation.name), {"action": "redirect", "qr_svg": None, "pairing_token": None}
		)


class TwintAsItIs:
	"""Only what TWINT's real driver offers: it has no `get_status`, the payments app asks its bridge."""

	create_intent = StubDriver.create_intent

	def __init__(self):
		self.requests, self.next_action = [], ("display_qr_payload", QR_PAYLOAD)
		self.reading = {"success": True, "order_status": "IN_PROGRESS", "transaction_status": "ORDER_PENDING"}
		self.calls = []

	def _resolve_merchant_uuid(self, metadata):
		return "zz-merchant"

	def _call_bridge(self, operation, merchant_uuid, payload):
		self.calls.append(operation)
		return self.reading

	def _map_status(self, raw_status):
		from payments.drivers.twint.php_bridge_driver import TwintPHPBridgeDriver

		return TwintPHPBridgeDriver._map_status(self, raw_status)

	def cancel_intent(self, provider_intent_id):
		from payments.drivers.base import DriverResponse

		self.calls.append("cancel_payment")
		return DriverResponse(status="canceled", provider_intent_id=provider_intent_id)


class WalleeAsItIs:
	"""Only what Wallee's real web driver offers: no `get_status`, the transaction is read on its service."""

	cancel_intent = TwintAsItIs.cancel_intent

	def __init__(self):
		self.requests, self.next_action = [], None
		self.calls = []
		self.transaction = SimpleNamespace(state="PENDING")
		self.service = MagicMock()
		self.service.get_payment_transactions_id.return_value = self.transaction
		self._wallee_provider = SimpleNamespace(space_id=1)

	def _services(self):
		return (self.service, None)

	def create_intent(self, request):
		answer = StubDriver.create_intent(self, request)
		# Wallee numbers its transactions.
		answer.provider_intent_id = self.transaction_id = str(int(frappe.generate_hash(length=8), 16))
		return answer


class TestSwissPaymentsAreReadAsTheProvidersAre(SwissGatewayCase):
	def open_payment(self, driver, gateway: str, label: str):
		for target in ("payments.api.intent.resolve_driver", "payments.drivers.registry.resolve_driver"):
			patcher = patch(target, return_value=driver)
			patcher.start()
			self.addCleanup(patcher.stop)
		# The bridge's job runs after the commit, inline in a test: held back, so that the release is seen as the
		# buyer's own request sees it.
		bridge = patch("commera.commera_swiss_payments.bridge.on_payment_intent_update")
		bridge.start()
		self.addCleanup(bridge.stop)
		self.enable_gateway(gateway)
		_quotation, request = self.make_quotation_and_request(label)
		return request

	def assert_paid_and_kept(self, request):
		self.assertFalse(request.release_if_unpaid())
		self.assertEqual(frappe.db.get_value(request.doctype, request.name, "status"), "Paid")

	def test_a_twint_payment_left_open_makes_room_for_another(self):
		driver = TwintAsItIs()
		request = self.open_payment(driver, "twint", "TWINT")

		self.assertTrue(request.release_if_unpaid())
		self.assertEqual(driver.calls, ["monitor_status", "cancel_payment"])

	def test_a_twint_payment_the_buyer_confirmed_is_paid(self):
		driver = TwintAsItIs()
		request = self.open_payment(driver, "twint", "TWINT")
		driver.reading = {"success": True, "order_status": "SUCCESS", "transaction_status": "ORDER_OK"}

		self.assert_paid_and_kept(request)
		self.assertNotIn("cancel_payment", driver.calls)

	def test_a_wallee_payment_left_open_makes_room_for_another(self):
		driver = WalleeAsItIs()
		request = self.open_payment(driver, "wallee", "Wallee")

		self.assertTrue(request.release_if_unpaid())
		driver.service.get_payment_transactions_id.assert_called_with(int(driver.transaction_id), 1)

	def test_a_wallee_payment_that_was_made_is_paid(self):
		driver = WalleeAsItIs()
		request = self.open_payment(driver, "wallee", "Wallee")
		driver.transaction.state = "FULFILL"

		self.assert_paid_and_kept(request)
		self.assertNotIn("cancel_payment", driver.calls)

	def test_a_provider_that_cannot_be_read_does_not_break_the_checkout(self):
		driver = WalleeAsItIs()
		request = self.open_payment(driver, "wallee", "Wallee")
		driver.service.get_payment_transactions_id.side_effect = ConnectionError

		self.assertTrue(request.release_if_unpaid())  # the cancellation still answers

	def test_the_providers_still_offer_what_is_called_on_them(self):
		from payments.api import twint
		from payments.drivers.payrexx.web_driver import PayrexxWebDriver
		from payments.drivers.twint.web_driver import TwintWebDriver
		from payments.drivers.wallee import terminal_driver
		from payments.drivers.wallee.web_driver import WalleeWebDriver

		for owner, name in (
			(PayrexxWebDriver, "get_status"),
			(TwintWebDriver, "_call_bridge"),
			(TwintWebDriver, "_resolve_merchant_uuid"),
			(TwintWebDriver, "cancel_intent"),
			(WalleeWebDriver, "_services"),
			(WalleeWebDriver, "_wallee_provider"),
			(WalleeWebDriver, "cancel_intent"),
			(twint, "_process_one_intent"),
			(terminal_driver, "_state_value"),
			(terminal_driver, "_TX_STATE_TO_STATUS"),
		):
			self.assertTrue(hasattr(owner, name), f"{owner.__name__}.{name}")
