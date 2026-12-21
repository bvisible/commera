# //// Neoffice — added file (no upstream equivalent). PayPal as its own payment line.
"""PayPal's money is taken once, by our own sync, and never for a request that is closed."""

import json
from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from bwh_payments_core.engine.webhook import apply_payment_event
from frappe.tests import IntegrationTestCase
from frappe.utils import get_url
from frappe.utils.data import flt

from commera.api.admin.payments import get_payment_registry
from commera.commera_payment_gateways.connectors import get_connector_doctypes
from commera.commera_payment_gateways.paypal.client import PayPalRefused
from commera.commera_payment_gateways.paypal.gateway import SETTINGS_DOCTYPE, format_amount
from commera.commera_payment_gateways.paypal.stub import WRONG_SECRET, StubPayPalClient

LINE = "PayPal"
WEBHOOK_ID = "WH-COMMERA-TEST"


class PayPalCase(IntegrationTestCase):
	def setUp(self):
		StubPayPalClient.reset()
		settings = frappe.get_single(SETTINGS_DOCTYPE)
		settings.update(
			{
				"client_id": "paypal-test-client",
				"client_secret": "paypal-test-secret",
				"webhook_id": WEBHOOK_ID,
				"mode": "Test",
				"success_url": get_url("/account/orders/confirmation"),
				"failure_url": get_url("/cart/checkout"),
			}
		)
		settings.save(ignore_permissions=True)
		if not frappe.db.exists("Payment Gateway Profile", LINE):
			frappe.get_doc(
				{"doctype": "Payment Gateway Profile", "name": LINE, "gateway_settings": SETTINGS_DOCTYPE}
			).insert(ignore_permissions=True)
		frappe.db.set_value("Payment Gateway Profile", LINE, "enabled", 1)
		self.reference = frappe.get_doc({"doctype": "ToDo", "description": "PayPal payment"}).insert()

	def settings(self):
		return frappe.get_single(SETTINGS_DOCTYPE)

	def make_request(self, amount: float = 100.0):
		return frappe.get_doc(
			{
				"doctype": "Gateway Payment Request",
				"gateway": LINE,
				"amount": amount,
				"currency_code": "CHF",
				"ref_doctype": "ToDo",
				"ref_docname": self.reference.name,
			}
		).insert(ignore_permissions=True)

	def approve_and_sync(self, request):
		StubPayPalClient.approve(request.order_ref)
		request.sync_status()
		request.reload()

	def paid_request(self, amount: float = 100.0):
		request = self.make_request(amount)
		self.approve_and_sync(request)
		return request

	def signed(self, event: dict) -> tuple[bytes, dict]:
		payload = json.dumps(event).encode()
		return payload, {
			"Paypal-Auth-Algo": "SHA256withRSA",
			"Paypal-Cert-Url": "https://api.paypal.test/cert",
			"Paypal-Transmission-Id": "transmission-1",
			"Paypal-Transmission-Sig": StubPayPalClient.sign(WEBHOOK_ID, payload),
			"Paypal-Transmission-Time": "2026-12-21T10:00:00Z",
		}


class TestPayPalLine(PayPalCase):
	def test_paypal_is_a_line_of_its_own_with_its_rules(self):
		self.assertIn(SETTINGS_DOCTYPE, get_connector_doctypes())
		self.assertIn("paypal", {entry["slug"] for entry in get_payment_registry()})
		for fieldname in ("neo_shops", "neo_customer_groups", "neo_fee_percent", "neo_terms"):
			with self.subTest(field=fieldname):
				self.assertTrue(frappe.get_meta(SETTINGS_DOCTYPE).has_field(fieldname))

	def test_whole_currencies_take_no_cents(self):
		self.assertEqual(format_amount(10.5, "CHF"), "10.50")
		self.assertEqual(format_amount(100, "JPY"), "100")
		with self.assertRaises(frappe.ValidationError):
			format_amount(100.5, "JPY")

	def test_wrong_keys_are_refused_before_the_line_turns_on(self):
		settings = self.settings()
		settings.client_secret = WRONG_SECRET
		settings.save(ignore_permissions=True)

		with self.assertRaises(frappe.ValidationError) as refused:
			self.settings().test_connection()

		self.assertNotIsInstance(refused.exception, PayPalRefused)


class TestPayPalMoney(PayPalCase):
	def test_the_order_is_for_the_amount_and_names_the_request(self):
		request = self.make_request(118.9)

		body, _request_id = StubPayPalClient.created[0]
		unit = body["purchase_units"][0]
		context = body["payment_source"]["paypal"]["experience_context"]
		self.assertEqual(body["intent"], "CAPTURE")
		self.assertEqual(unit["amount"], {"currency_code": "CHF", "value": "118.90"})
		self.assertEqual(unit["custom_id"], request.name)
		self.assertTrue(context["return_url"].endswith(f"reference_id={request.name}"))
		self.assertEqual(context["shipping_preference"], "NO_SHIPPING")
		self.assertTrue(request.order_url.startswith("https://paypal.test/"))
		self.assertEqual(request.status, "Pending")
		self.assertEqual(StubPayPalClient.captures, [])

	def test_an_approved_order_is_captured_once(self):
		request = self.paid_request()

		self.assertEqual(request.status, "Paid")
		self.assertEqual(request.gateway_transaction_ref, f"C{request.order_ref}")
		request.sync_status()
		self.assertEqual(StubPayPalClient.captures, [(request.order_ref, f"capture-{request.order_ref}")])

	def test_an_order_not_approved_is_never_captured(self):
		request = self.make_request()

		request.sync_status()
		request.reload()

		self.assertEqual(request.status, "Pending")
		self.assertEqual(StubPayPalClient.captures, [])

	def test_a_declined_buyer_is_not_paid(self):
		request = self.make_request()
		StubPayPalClient.refused_capture = "INSTRUMENT_DECLINED"

		self.approve_and_sync(request)

		self.assertEqual(request.status, "Not Paid")

	def test_a_released_cart_never_takes_the_money(self):
		request = self.make_request()

		self.assertTrue(request.release_if_unpaid())
		request.reload()
		self.assertEqual(request.status, "Cancelled")
		StubPayPalClient.approve(request.order_ref)

		self.assertEqual(self.settings().get_payment_result(request.order_ref).status, "Pending")
		self.assertEqual(StubPayPalClient.captures, [])

	def test_a_capture_on_its_way_keeps_the_cart(self):
		request = self.make_request()
		StubPayPalClient.next_capture_status = "PENDING"

		self.approve_and_sync(request)

		self.assertEqual(request.status, "Pending")
		self.assertFalse(request.release_if_unpaid())

	def test_refunds_go_back_on_the_capture_and_fill_the_ledger(self):
		request = self.paid_request(100)

		with testing.without_commits():
			request.refund(40)
			request.reload()
			self.assertEqual(request.status, "Partially Refunded")
			self.assertEqual(flt(request.refund_amount), 40)
			capture_id, body, _request_id = StubPayPalClient.refunded[0]
			self.assertEqual(capture_id, f"C{request.order_ref}")
			self.assertEqual(body, {"amount": {"currency_code": "CHF", "value": "40.00"}})

			request.refund()
			request.reload()

		self.assertEqual(request.status, "Refunded")
		self.assertEqual(
			frappe.get_all("Gateway Refund", {"payment_request": request.name}, pluck="status"),
			["Processed", "Processed"],
		)

	def test_a_refund_paypal_refuses_is_kept_as_failed(self):
		request = self.paid_request(100)
		StubPayPalClient.next_refund_status = "FAILED"

		with testing.without_commits(), self.assertRaises(frappe.ValidationError):
			request.refund(10)

		self.assertEqual(
			frappe.get_all("Gateway Refund", {"payment_request": request.name}, pluck="status"), ["Failed"]
		)


class TestPayPalWebhook(PayPalCase):
	def test_a_webhook_without_paypals_proof_is_refused(self):
		payload, headers = self.signed({"id": "WH-1", "event_type": "CHECKOUT.ORDER.APPROVED"})

		with self.assertRaises(frappe.ValidationError):
			self.settings().handle_webhook(payload, {})
		with self.assertRaises(frappe.ValidationError):
			self.settings().handle_webhook(payload + b" ", headers)

	def test_the_approval_webhook_leaves_the_capture_to_our_sync(self):
		request = self.make_request()
		StubPayPalClient.approve(request.order_ref)
		payload, headers = self.signed(
			{
				"id": "WH-2",
				"event_type": "CHECKOUT.ORDER.APPROVED",
				"resource": {"id": request.order_ref, "purchase_units": [{"custom_id": request.name}]},
			}
		)

		event = self.settings().handle_webhook(payload, headers)

		self.assertEqual(
			(event.session_id, event.status, event.sync_status, event.reference),
			(request.order_ref, "Pending", True, request.name),
		)
		self.assertEqual(StubPayPalClient.captures, [])
		apply_payment_event(request, event)
		request.reload()
		self.assertEqual(request.status, "Paid")
		self.assertEqual(len(StubPayPalClient.captures), 1)

	def test_a_refund_made_at_paypal_names_its_capture(self):
		payload, headers = self.signed(
			{
				"id": "WH-3",
				"event_type": "PAYMENT.CAPTURE.REFUNDED",
				"resource": {
					"id": "RF-1",
					"status": "COMPLETED",
					"amount": {"currency_code": "CHF", "value": "12.00"},
					"links": [{"rel": "up", "href": "https://api.paypal.test/v2/payments/captures/CAP-9"}],
				},
			}
		)

		event = self.settings().handle_webhook(payload, headers)

		self.assertEqual(
			(event.refund_id, event.status, event.refund_amount, event.transaction_ref),
			("RF-1", "succeeded", 12.0, "CAP-9"),
		)


class TestPayPalStaysOnItsLine(PayPalCase):
	"""With PayPal sold on its own line, no other provider's page offers it beside."""

	def stripe_session(self) -> dict:
		StubStripeClient.reset()
		frappe.get_single("Stripe Gateway Settings").get_client().create_checkout_session(
			{
				"line_items": [{"price_data": {"currency": "chf"}}],
				"success_url": get_url("/paid"),
				"cancel_url": get_url("/cancelled"),
			}
		)
		return StubStripeClient.created_sessions[-1]

	def test_stripes_page_leaves_paypal_out_while_the_line_is_on(self):
		self.assertEqual(self.stripe_session().get("excluded_payment_method_types"), ["paypal"])

		frappe.db.set_value("Payment Gateway Profile", LINE, "enabled", 0)

		self.assertNotIn("excluded_payment_method_types", self.stripe_session())

	def test_payrexxs_page_leaves_paypal_out_while_the_line_is_on(self):
		settings = frappe.get_single("Payrexx Gateway Settings")
		customer = {"email": "buyer@example.ch"}

		with patch.object(type(settings), "account_methods", return_value=["twint", "visa", "paypal"]):
			self.assertEqual(
				settings.get_intent_metadata("REF", customer)["payment_methods"], ["twint", "visa"]
			)
			frappe.db.set_value("Payment Gateway Profile", LINE, "enabled", 0)
			self.assertNotIn("payment_methods", settings.get_intent_metadata("REF", customer))
