# //// Neoffice — added file (no upstream equivalent). PayPal as its own payment line.
"""PayPal's money is taken once, by our own sync, and never for a request that is closed."""

import json
from unittest.mock import Mock, patch

import frappe
from bwh_payments_core import testing
from bwh_payments_core.connectors import GatewayUnavailableError
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from bwh_payments_core.engine.webhook import apply_payment_event
from frappe.tests import IntegrationTestCase
from frappe.utils import get_url
from frappe.utils.data import flt

from commera.api.admin.payments import get_payment_registry, save_payment_integration
from commera.checkout.neo_payments import get_gateway_address
from commera.checkout.payments import get_gateway_customer
from commera.commera_payment_gateways.connectors import (
	clear_available_payment_modes,
	get_connector_doctypes,
)
from commera.commera_payment_gateways.paypal.client import LivePayPalClient, PayPalRefused
from commera.commera_payment_gateways.paypal.gateway import SETTINGS_DOCTYPE, WEBHOOK_EVENTS, format_amount
from commera.commera_payment_gateways.paypal.stub import WRONG_SECRET, StubPayPalClient
from commera.commera_swiss_payments.actions import (
	get_payment_action,
	get_provider_buttons,
	page_draws_forms,
)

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

	def signed(self, event: dict, webhook_id: str = WEBHOOK_ID) -> tuple[bytes, dict]:
		payload = json.dumps(event).encode()
		return payload, {
			"Paypal-Auth-Algo": "SHA256withRSA",
			"Paypal-Cert-Url": "https://api.paypal.test/cert",
			"Paypal-Transmission-Id": "transmission-1",
			"Paypal-Transmission-Sig": StubPayPalClient.sign(webhook_id, payload),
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

	def test_a_refund_whose_answer_was_lost_is_found_at_paypal_and_not_sent_twice(self):
		request = self.paid_request(100)
		at_paypal = StubPayPalClient.refund_capture

		def lose_the_answer(*asked, **named):
			at_paypal(*asked, **named)
			raise GatewayUnavailableError("PayPal did not answer")

		with testing.without_commits():
			with patch.object(StubPayPalClient, "refund_capture", lose_the_answer):
				with self.assertRaises(GatewayUnavailableError):
					request.refund(40)
			self.assertEqual(self.refunds_of(request), [("Pending", None)])

			request.reload().sync_refunds()

		self.assertEqual(self.refunds_of(request), [("Processed", next(iter(StubPayPalClient.refunds)))])
		self.assertEqual(flt(request.reload().refund_amount), 40)

	def test_a_refund_paypal_was_still_working_on_is_no_refusal(self):
		for status_code, left in ((408, "Pending"), (409, "Pending"), (422, "Failed")):
			with self.subTest(status_code):
				request = self.paid_request(100)
				no = PayPalRefused("Try again", status_code=status_code)
				with (
					testing.without_commits(),
					patch.object(StubPayPalClient, "refund_capture", side_effect=no),
				):
					with self.assertRaises(PayPalRefused):
						request.refund(40)
				self.assertEqual(self.refunds_of(request), [(left, None)])

	def refunds_of(self, request) -> list:
		rows = frappe.get_all("Gateway Refund", {"payment_request": request.name}, ["status", "refund_id"])
		return [(row.status, row.refund_id) for row in rows]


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


class TestPayPalAddsItsWebhook(PayPalCase):
	"""The merchant pastes two keys: the shop adds its webhook at PayPal itself, once for its address."""

	def save_keys(self) -> dict:
		return save_payment_integration(
			"paypal", 1, {"client_id": "paypal-test-client", "client_secret": "paypal-test-secret"}
		)

	def test_saving_the_keys_adds_the_webhook(self):
		card = self.save_keys()

		[webhook] = StubPayPalClient.webhooks
		self.assertTrue(webhook["url"].endswith("commera_payment_gateways.api.handle_webhook?gateway=PayPal"))
		self.assertEqual([event["name"] for event in webhook["event_types"]], list(WEBHOOK_EVENTS))
		self.assertEqual(self.settings().webhook_id, webhook["id"])
		self.assertIsNone(card.get("warning"))
		self.assertTrue(card["enabled"])

	def test_the_merchant_has_no_webhook_to_type_or_copy(self):
		card = self.save_keys()

		fields = {field["fieldname"] for group in card["groups"] for field in group["fields"]}
		self.assertNotIn("webhook_id", fields)
		self.assertLessEqual({"client_id", "client_secret"}, fields)
		self.assertIsNone(card["webhook_url"])

	def test_a_second_save_keeps_the_same_webhook(self):
		self.save_keys()
		StubPayPalClient.webhook_calls.clear()

		self.save_keys()

		self.assertEqual(len(StubPayPalClient.webhooks), 1)
		self.assertEqual(StubPayPalClient.webhook_calls, ["list"])

	def test_a_webhook_already_there_is_taken_back_with_the_events_it_lacks(self):
		self.save_keys()
		StubPayPalClient.webhooks[0]["event_types"] = [
			{"name": "CHECKOUT.ORDER.APPROVED"},
			{"name": "CUSTOMER.DISPUTE.CREATED"},
		]
		self.settings().db_set("webhook_id", None)

		self.save_keys()

		[webhook] = StubPayPalClient.webhooks
		self.assertEqual(
			{event["name"] for event in webhook["event_types"]}, {*WEBHOOK_EVENTS, "CUSTOMER.DISPUTE.CREATED"}
		)
		self.assertEqual(self.settings().webhook_id, webhook["id"])

	def test_the_webhook_of_another_address_is_left_alone(self):
		other = {"id": "WHOTHER", "url": "https://other.test/hook", "event_types": []}
		StubPayPalClient.webhooks.append(dict(other))

		self.save_keys()

		self.assertEqual(StubPayPalClient.webhooks[0], other)
		self.assertEqual(self.settings().webhook_id, StubPayPalClient.webhooks[1]["id"])

	def test_two_saves_at_once_share_one_webhook(self):
		self.save_keys()
		[webhook] = StubPayPalClient.webhooks

		self.settings().db_set("webhook_id", None)
		# The first look finds nothing: the other save adds the webhook just after.
		with patch.object(StubPayPalClient, "list_webhooks", side_effect=[[], [webhook]]):
			self.assertIsNone(self.settings().register_webhook(webhook["url"]))

		self.assertEqual(len(StubPayPalClient.webhooks), 1)
		self.assertEqual(self.settings().webhook_id, webhook["id"])

	def test_a_refused_webhook_is_told_and_the_line_stays_on(self):
		for trouble, reason in (("refused", "Not a valid webhook URL"), ("silent", "did not answer")):
			with self.subTest(trouble=trouble):
				StubPayPalClient.webhook_trouble = trouble

				card = self.save_keys()

				self.assertIn(reason, card["warning"])
				self.assertTrue(card["enabled"])
				self.assertEqual(StubPayPalClient.webhooks, [])

	def test_a_webhook_whose_events_could_not_be_completed_is_kept_all_the_same(self):
		self.save_keys()
		StubPayPalClient.webhooks[0]["event_types"] = [{"name": "CHECKOUT.ORDER.APPROVED"}]
		self.settings().db_set("webhook_id", None)
		StubPayPalClient.webhook_trouble = "events"

		card = self.save_keys()

		self.assertIn("did not answer", card["warning"])
		self.assertEqual(self.settings().webhook_id, StubPayPalClient.webhooks[0]["id"])

	def test_other_keys_or_the_other_mode_forget_the_webhook_of_the_old_ones(self):
		for change in ({"client_id": "another-client"}, {"mode": "Live"}):
			with self.subTest(change=change):
				self.save_keys()
				self.assertTrue(self.settings().webhook_id)
				StubPayPalClient.webhook_trouble = "refused"
				StubPayPalClient.webhooks.clear()

				save_payment_integration("paypal", 1, change)

				self.assertFalse(self.settings().webhook_id)
				StubPayPalClient.webhook_trouble = None

	def test_an_event_signed_for_the_webhook_the_shop_added_is_taken(self):
		self.save_keys()
		request = self.make_request()
		StubPayPalClient.approve(request.order_ref)
		event = {"id": "WH-4", "event_type": "CHECKOUT.ORDER.APPROVED", "resource": {"id": request.order_ref}}
		payload, headers = self.signed(event, StubPayPalClient.webhooks[0]["id"])

		self.assertEqual(
			self.settings().handle_webhook(payload, headers).session_id,
			request.order_ref,
		)


class TestPayPalButton(PayPalCase):
	"""The checkout draws PayPal's own button: the page gets the public Client ID and the id of our order, no more."""

	def button(self) -> dict | None:
		clear_available_payment_modes()
		return get_provider_buttons().get(LINE)

	def set_mode(self, mode: str):
		settings = self.settings()
		settings.mode = mode
		settings.save(ignore_permissions=True)

	def test_the_page_gets_what_the_button_needs_and_never_the_secret(self):
		button = self.button()

		self.assertEqual(set(button), {"provider", "client_id", "script_url", "locale", "card"})
		self.assertEqual(button["client_id"], "paypal-test-client")
		self.assertTrue(button["script_url"].startswith("https://www.sandbox.paypal.com/"))
		self.assertNotIn("paypal-test-secret", json.dumps(get_provider_buttons()))

		self.set_mode("Live")
		self.assertTrue(self.button()["script_url"].startswith("https://www.paypal.com/"))

	def test_a_language_the_button_does_not_know_reads_english(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for lang, locale in (("fr", "fr-CH"), ("de-CH", "de-CH"), ("ar", "en-CH")):
			with self.subTest(lang=lang):
				frappe.local.lang = lang
				self.assertEqual(self.button()["locale"], locale)

	def test_a_line_that_is_off_has_no_button(self):
		frappe.db.set_value("Payment Gateway Profile", LINE, "enabled", 0)

		self.assertIsNone(self.button())

	def test_the_window_shows_the_order_of_the_request_and_leads_to_its_confirmation(self):
		request = self.make_request()

		window = self.settings().get_embedded_form(request.order_ref)

		self.assertEqual((window["provider"], window["order_id"]), ("paypal", request.order_ref))
		self.assertTrue(
			window["confirmation_url"].endswith(f"/account/orders/confirmation?reference_id={request.name}")
		)
		self.assertTrue(window["confirmation_url"].startswith("/"))
		self.assertEqual(StubPayPalClient.captures, [])

	def test_a_page_that_draws_it_gets_the_window_and_any_other_paypals_page(self):
		request = self.make_request()

		with patch(
			"commera.commera_swiss_payments.actions.get_open_gateway_payment_request",
			return_value=request.name,
		):
			drawn = get_payment_action("QUOTATION", draws_form=True)
			sent = get_payment_action("QUOTATION")

		self.assertEqual((drawn["action"], drawn["embed"]["order_id"]), ("embed", request.order_ref))
		self.assertEqual((sent["action"], sent.get("embed")), ("redirect", None))


class TestPayPalWithoutAnAccount(PayPalCase):
	"""Nobody is pushed to open a PayPal account: a card is enough, and PayPal's own page never opens on a sign-up."""

	def setUp(self):
		super().setUp()
		frappe.db.set_value("Payment Gateway Profile", {"name": ("!=", LINE)}, "enabled", 0)

	def turn_on(self, settings: str):
		profile = frappe.db.get_value("Payment Gateway Profile", {"gateway_settings": settings})
		if not profile:
			profile = settings.replace(" Gateway Settings", "")
			frappe.get_doc(
				{"doctype": "Payment Gateway Profile", "name": profile, "gateway_settings": settings}
			).insert(ignore_permissions=True)
		frappe.db.set_value("Payment Gateway Profile", profile, "enabled", 1)

	def takes_a_card(self) -> bool:
		clear_available_payment_modes()
		return get_provider_buttons()[LINE]["card"]

	def make_buyer(self, **address) -> dict:
		doc = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "ZZ PayPal buyer",
				"address_type": "Billing",
				"address_line1": "Rue du Test 1",
				"city": "Lausanne",
				"pincode": "1003",
				"country": "Switzerland",
				**address,
			}
		).insert(ignore_permissions=True)
		return {
			"customer_email": "buyer@example.ch",
			"customer_forenames": "Nina",
			"customer_surname": "Essai",
			"customer_phone": "079 123 45 67",
			"customer_address": doc.name,
		}

	def open_for(self, buyer: dict, draws: bool = True) -> dict:
		with page_draws_forms(draws):
			self.request = frappe.get_doc(
				{
					"doctype": "Gateway Payment Request",
					"gateway": LINE,
					"amount": 100,
					"currency_code": "CHF",
					"ref_doctype": "ToDo",
					"ref_docname": self.reference.name,
					**buyer,
				}
			).insert(ignore_permissions=True)
		return StubPayPalClient.created[-1][0]["payment_source"]["paypal"]

	def test_the_card_button_is_for_a_shop_without_another_card_line(self):
		self.assertTrue(self.takes_a_card())

		self.turn_on("Twint Gateway Settings")
		self.assertTrue(self.takes_a_card())

		# Left on by an older shop, with no connector to charge it: it takes nothing.
		self.turn_on("Razorpay Gateway Settings")
		self.assertTrue(self.takes_a_card())

		self.turn_on("Stripe Gateway Settings")
		self.assertFalse(self.takes_a_card())

	def test_a_payrexx_account_for_twint_alone_leaves_the_card_to_paypal(self):
		self.turn_on("Payrexx Gateway Settings")
		payrexx = type(frappe.get_single("Payrexx Gateway Settings"))
		for methods, card in ((["twint"], True), (["twint", "visa"], False), ([], False)):
			with (
				self.subTest(methods=methods),
				patch("commera.commera_swiss_payments.gateway.has_payments", return_value=True),
				patch.object(payrexx, "account_methods", return_value=methods),
			):
				self.assertEqual(self.takes_a_card(), card)

	def test_paypals_window_opens_on_the_login_and_its_page_on_a_card_form(self):
		buyer = self.make_buyer()

		self.assertEqual(self.open_for(buyer)["experience_context"]["landing_page"], "LOGIN")
		self.assertEqual(
			self.open_for(buyer, draws=False)["experience_context"]["landing_page"], "GUEST_CHECKOUT"
		)

		self.turn_on("Stripe Gateway Settings")
		self.assertEqual(self.open_for(buyer, draws=False)["experience_context"]["landing_page"], "LOGIN")

	def test_paypals_page_speaks_the_language_of_the_shop(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "fr"

		self.assertEqual(self.open_for({})["experience_context"]["locale"], "fr-CH")

	def test_the_form_asks_for_the_card_alone_when_the_order_knows_its_buyer(self):
		wallet = self.open_for(self.make_buyer(state="Vaud"))

		del wallet["experience_context"]
		# No canton: one PayPal does not place makes its form ask for the address again (sandbox, 22.12.2026).
		self.assertEqual(
			wallet,
			{
				"email_address": "buyer@example.ch",
				"name": {"given_name": "Nina", "surname": "Essai"},
				"phone": {"phone_number": {"national_number": "41791234567"}},
				"address": {
					"address_line_1": "Rue du Test 1",
					"admin_area_2": "Lausanne",
					"postal_code": "1003",
					"country_code": "CH",
				},
			},
		)

	def test_what_the_order_does_not_know_is_left_to_paypals_form(self):
		wallet = self.open_for({"customer_email": "guest@example.ch", "customer_phone": "12"})

		self.assertEqual(set(wallet), {"experience_context", "email_address"})

	def test_a_detail_paypal_cannot_read_does_not_cost_the_sale(self):
		StubPayPalClient.refuses_buyer = True

		wallet = self.open_for(self.make_buyer())

		self.assertEqual(set(wallet), {"experience_context"})
		first, second = StubPayPalClient.created
		self.assertEqual(first[0]["purchase_units"], second[0]["purchase_units"])
		self.assertNotEqual(first[1], second[1])

	def test_a_refusal_that_is_not_about_the_buyer_is_not_asked_twice(self):
		buyer = self.make_buyer()
		refused = PayPalRefused("Not permitted", issue="NOT_AUTHORIZED", status_code=403)
		with patch.object(StubPayPalClient, "create_order", side_effect=refused) as asked:
			with self.assertRaises(PayPalRefused):
				self.open_for(buyer)

		self.assertEqual(asked.call_count, 1)

	def test_a_guest_who_collects_sends_no_address_of_an_earlier_buyer(self):
		cart = frappe._dict(
			custom_guest_cart_key="key",
			custom_is_store_pickup=1,
			contact_email="buyer@example.ch",
			# What ERPNext puts on the cart: the address of the customer this e-mail once made.
			customer_address=self.make_buyer(phone="079 123 45 67")["customer_address"],
		)

		self.assertIsNone(get_gateway_address(cart))
		self.assertFalse(get_gateway_customer(cart)["customer_phone"])

		cart.custom_is_store_pickup = 0
		self.assertEqual(get_gateway_address(cart), cart.customer_address)
		self.assertEqual(get_gateway_customer(cart)["customer_phone"], "079 123 45 67")


class TestPayPalWebhookCalls(IntegrationTestCase):
	"""What leaves for PayPal, and how its own words come back (answers read from its sandbox, 22.12.2026)."""

	def ask(self, action, status_code: int = 200, answer: dict | None = None):
		client = LivePayPalClient("id", "secret", "Test")
		client.token = "token"
		response = Mock(status_code=status_code, content=b"{}", json=lambda: answer or {})
		with patch("requests.request", return_value=response) as sent:
			try:
				return action(client), sent.call_args
			except PayPalRefused as error:
				return error, sent.call_args

	def test_the_webhook_is_created_with_its_address_and_events(self):
		_webhook, call = self.ask(
			lambda client: client.create_webhook("https://shop.test/hook", ["A.B"]), answer={"id": "WH1"}
		)

		self.assertEqual(call.args, ("POST", "https://api-m.sandbox.paypal.com/v1/notifications/webhooks"))
		self.assertEqual(
			json.loads(call.kwargs["data"]),
			{"url": "https://shop.test/hook", "event_types": [{"name": "A.B"}]},
		)

	def test_its_events_are_replaced_by_a_patch(self):
		_webhook, call = self.ask(lambda client: client.set_webhook_events("WH1", ["A.B"]))

		self.assertEqual(
			call.args, ("PATCH", "https://api-m.sandbox.paypal.com/v1/notifications/webhooks/WH1")
		)
		self.assertEqual(
			json.loads(call.kwargs["data"]),
			[{"op": "replace", "path": "/event_types", "value": [{"name": "A.B"}]}],
		)

	def test_an_answer_that_is_not_paypals_is_no_answer(self):
		client = LivePayPalClient("id", "secret", "Test")
		client.token = "token"
		page = Mock(status_code=200, content=b"<html>", json=Mock(side_effect=ValueError))
		with patch("requests.request", return_value=page), self.assertRaises(GatewayUnavailableError):
			client.list_webhooks()
		nothing = Mock(status_code=201, content=b"{}", json=lambda: {})
		with patch("requests.request", return_value=nothing), self.assertRaises(GatewayUnavailableError):
			client.create_webhook("https://shop.test/hook", [])

	def test_the_reason_is_paypals_own_and_not_invalid_data(self):
		refused, _call = self.ask(
			lambda client: client.create_webhook("http://shop.test", []),
			400,
			{
				"name": "VALIDATION_ERROR",
				"message": "Invalid data provided",
				"details": [{"field": "url", "location": "body", "issue": "Not a valid webhook URL"}],
			},
		)

		self.assertIn("Not a valid webhook URL", str(refused))

	def test_an_address_already_known_is_named_by_its_issue(self):
		refused, _call = self.ask(
			lambda client: client.create_webhook("https://shop.test/hook", []),
			400,
			{"name": "WEBHOOK_URL_ALREADY_EXISTS", "message": "Webhook URL already exists"},
		)

		self.assertEqual(refused.issue, "WEBHOOK_URL_ALREADY_EXISTS")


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
