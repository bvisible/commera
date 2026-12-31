# //// Neoffice — added file (no upstream equivalent). The card is typed on the checkout page.
"""Stripe's own fields in the line of the card, and Wallee's lightbox or iFrame as `Wallee Settings` says: the payment session
tells the checkout page what to mount. Redirect stays what it was."""

import time
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
import stripe
from bwh_payments_core.connectors.stripe.base import StripeCheckoutSession
from bwh_payments_core.connectors.stripe.gateway import StripeGateway
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.tests import IntegrationTestCase

from commera.commera_payment_gateways import neoffice_stripe
from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
	GATEWAY,
	configure_stripe_gateway,
	remove_stripe_gateway,
)
from commera.commera_payment_gateways.stripe_embedded import EmbeddedStripeClient
from commera.commera_swiss_payments.actions import get_payment_action, page_draws_forms
from commera.commera_swiss_payments.gateway import PayrexxGateway, confirmation_url
from commera.sdk import checkout as sdk_checkout
from commera.sdk.format import money
from commera.tests import test_payment_hooks as hooks
from commera.tests import test_swiss_payments as swiss

LIGHTBOX = "https://wallee.example.test/lightbox.js"
IFRAME = "https://wallee.example.test/iframe.js"
METHODS = [{"id": 7, "name": "Card (simulated)", "resolved_title": {"en-US": "Card", "fr-FR": "Carte"}}]


class PaymentIntents:
	"""Stripe's side of the payments typed in the page: it keeps what it is asked, and refuses TWINT when told to."""

	def __init__(self):
		self.asked, self.payments, self.refuses_twint = [], {}, False

	def create(self, params):
		self.asked.append(params)
		if self.refuses_twint and "twint" in params["payment_method_types"]:
			raise stripe.InvalidRequestError(
				"The payment method type twint is invalid.", "payment_method_types"
			)
		name = f"pi_{frappe.generate_hash(length=16)}"
		self.payments[name] = SimpleNamespace(
			id=name,
			status="requires_payment_method",
			client_secret=f"{name}_secret_zz",
			amount=params["amount"],
			currency=params["currency"],
			payment_method_types=params["payment_method_types"],
			last_payment_error=None,
			created=time.time(),
		)
		return self.payments[name]

	def retrieve(self, name):
		return self.payments[name]

	def cancel(self, name):
		if self.payments[name].status == "succeeded":
			raise stripe.InvalidRequestError("You cannot cancel a succeeded PaymentIntent.", "status")
		self.payments[name].status = "canceled"
		return self.payments[name]


class TestStripeOnThePage(IntegrationTestCase):
	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		remove_stripe_gateway()
		frappe.db.commit()

	def setUp(self):
		StubStripeClient.reset()
		self.addCleanup(
			hooks.set_sale_price_list, frappe.db.get_single_value("Commera Settings", "sale_price_list")
		)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()

	def open_request(self):
		return frappe.get_doc(
			{
				"doctype": "Gateway Payment Request",
				"gateway": GATEWAY,
				"amount": self.quotation.grand_total,
				"currency_code": self.quotation.currency,
				"company": self.quotation.company,
				"ref_doctype": "Quotation",
				"ref_docname": self.quotation.name,
				"customer_ref": self.quotation.party_name,
				"customer_email": self.contact_email,
			}
		).insert(ignore_permissions=True)

	def open_in_page(self):
		"""A request whose card is typed in the page, and Stripe's side of it."""
		intents = PaymentIntents()
		patcher = patch.object(
			StubStripeClient, "client", SimpleNamespace(payment_intents=intents), create=True
		)
		patcher.start()
		self.addCleanup(patcher.stop)
		with page_draws_forms(True):
			return self.open_request(), intents

	def test_the_card_is_typed_in_the_page(self):
		request, intents = self.open_in_page()

		self.assertEqual(StubStripeClient.created_sessions, [], "no page of Stripe's is opened")
		self.assertTrue(request.order_ref.startswith("pi_"))
		self.assertTrue(request.order_url.endswith("/cart/checkout"))
		[asked] = intents.asked
		self.assertEqual(asked["amount"], round(self.quotation.grand_total * 100))
		self.assertEqual(asked["payment_method_types"], ["card"])
		self.assertEqual(
			set(asked), {"amount", "currency", "description", "metadata", "payment_method_types"}
		)

		action = get_payment_action(self.quotation.name, draws_form=True)

		self.assertEqual(action["action"], "embed")
		embed = action["embed"]
		self.assertEqual(embed["client_secret"], f"{request.order_ref}_secret_zz")
		self.assertEqual((embed["amount"], embed["ways"]), (asked["amount"], ["card"]))
		self.assertIsNone(embed["twint"], "what the fields are drawn again with")
		self.assertIn(request.name, embed["confirmation_url"])
		self.assertEqual(embed["billing_details"]["email"], self.contact_email)
		self.assertRegex(embed["billing_details"]["address"]["country"], "^[A-Z]{2}$")

	def test_a_payment_typed_in_the_page_reads_as_stripe_says(self):
		request, intents = self.open_in_page()
		settings, payment = frappe.get_doc("Stripe Gateway Settings"), intents.payments[request.order_ref]

		for status, reads in (
			("requires_payment_method", "Pending"),
			("requires_action", "Pending"),
			("processing", "Pending"),
			("succeeded", "Paid"),
			("canceled", "Expired"),
		):
			with self.subTest(status=status):
				payment.status = status
				self.assertEqual(settings.get_payment_status(request.order_ref), reads)

	def test_a_payment_refused_on_the_way_back_is_over(self):
		"""TWINT refused in its app, a bank's page that says no: Stripe opens the payment again, and nobody comes back to it."""
		request, intents = self.open_in_page()
		payment = intents.payments[request.order_ref]
		payment.last_payment_error = {"code": "payment_intent_authentication_failure"}

		request.sync_status()

		self.assertEqual((request.status, payment.status), ("Expired", "canceled"))

	def test_a_payment_left_for_a_day_is_closed(self):
		request, intents = self.open_in_page()
		settings, payment = frappe.get_doc("Stripe Gateway Settings"), intents.payments[request.order_ref]

		payment.created = time.time() - 23 * 3600
		self.assertEqual(settings.get_payment_status(request.order_ref), "Pending")
		payment.created = time.time() - 25 * 3600
		payment.status = "processing"  # the bank still has it
		self.assertEqual(settings.get_payment_status(request.order_ref), "Pending")
		payment.status = "requires_action"
		self.assertEqual(settings.get_payment_status(request.order_ref), "Expired")
		self.assertEqual(payment.status, "canceled")

	def test_a_payment_made_while_it_was_being_closed_is_paid(self):
		request, intents = self.open_in_page()
		payment = intents.payments[request.order_ref]
		payment.created = time.time() - 25 * 3600

		def paid_meanwhile(_intents, _name):
			payment.status = "succeeded"
			raise stripe.InvalidRequestError("You cannot cancel a succeeded PaymentIntent.", "status")

		with patch.object(PaymentIntents, "cancel", paid_meanwhile):
			self.assertEqual(
				frappe.get_doc("Stripe Gateway Settings").get_payment_status(request.order_ref), "Paid"
			)

	def test_a_buyer_without_a_name_gives_none(self):
		request, _intents = self.open_in_page()
		request.db_set({"customer_forenames": None, "customer_surname": None})

		self.assertNotIn("name", neoffice_stripe.read_billing(request.order_ref))

	def test_an_open_payment_is_closed_and_a_paid_one_is_not(self):
		request, intents = self.open_in_page()
		client = frappe.get_doc("Stripe Gateway Settings").get_client()

		self.assertEqual(client.expire_checkout_session(request.order_ref).status, "expired")
		intents.payments[request.order_ref].status = "succeeded"
		self.assertRaises(stripe.InvalidRequestError, client.expire_checkout_session, request.order_ref)

	def test_a_trial_payment_is_over_once_the_shop_is_paid_for_real(self):
		request, _intents = self.open_in_page()
		refused = stripe.InvalidRequestError(
			"No such payment_intent; a similar object exists in test mode, but a live mode key was used.",
			"intent",
		)
		settings = frappe.get_doc("Stripe Gateway Settings")

		with patch.object(PaymentIntents, "retrieve", side_effect=refused):
			self.assertEqual(settings.get_payment_status(request.order_ref), "Expired")

	def test_stripe_tells_of_a_payment_typed_in_the_page(self):
		request, _intents = self.open_in_page()
		settings = frappe.get_doc("Stripe Gateway Settings")
		payload = frappe.as_json(
			{
				"id": "evt_zz",
				"type": "payment_intent.succeeded",
				"data": {"object": {"id": request.order_ref}},
			}
		).encode()

		with patch.object(StripeGateway, "handle_webhook", return_value=None) as checked:
			event = settings.handle_webhook(payload, {"Stripe-Signature": "t=1"})

		checked.assert_called_once()
		self.assertEqual((event.session_id, event.status), (request.order_ref, "Paid"))

	def test_twint_stands_beside_the_card_only_where_stripe_takes_it(self):
		twint = SimpleNamespace(METHOD="twint", fits=lambda amount, currency: amount <= 500000)

		with patch.object(neoffice_stripe, "find_twint", return_value=twint):
			self.assertEqual(neoffice_stripe.list_ways(4700, "chf"), ["card", "twint"])
			self.assertEqual(neoffice_stripe.list_ways(500001, "chf"), ["card"])
		with patch.object(neoffice_stripe, "find_twint", return_value=None):
			self.assertEqual(neoffice_stripe.list_ways(4700, "chf"), ["card"])

	def test_a_shop_with_its_own_twint_has_it_once(self):
		connected = {"settings": "ZZ", "on": True, "tells": True}

		with (
			patch.object(neoffice_stripe, "find_account", return_value=connected),
			patch.object(neoffice_stripe, "is_profile_on", side_effect=lambda label: label == "TWINT"),
		):
			self.assertIsNone(neoffice_stripe.find_twint())

	def test_twint_refused_by_stripe_leaves_the_card(self):
		intents, forgotten = PaymentIntents(), []
		intents.refuses_twint = True
		inner = SimpleNamespace(client=SimpleNamespace(payment_intents=intents))
		client = EmbeddedStripeClient(inner, lambda amount, currency: ["card", "twint"], forgotten.append)

		with page_draws_forms(True):
			session = client.create_checkout_session(self.ask())

		self.assertEqual(
			[asked["payment_method_types"] for asked in intents.asked], [["card", "twint"], ["card"]]
		)
		self.assertEqual((session.status, len(forgotten)), ("open", 1))

	def ask(self) -> dict:
		product = {"name": "ZZ"}
		price = {"currency": "chf", "unit_amount": 4700, "product_data": product}
		return {
			"mode": "payment",
			"line_items": [{"quantity": 1, "price_data": price}],
			"client_reference_id": "GPR-ZZ",
			"success_url": "https://shop.test/done",
			"cancel_url": "https://shop.test/invoice",
		}

	def test_an_invoice_is_paid_on_its_own_page(self):
		inner = SimpleNamespace(client=SimpleNamespace(payment_intents=PaymentIntents()))
		self.addCleanup(frappe.flags.pop, "commera_payment_label", None)
		frappe.flags.commera_payment_label = "Invoice ZZ-1"

		with page_draws_forms(True):
			session = EmbeddedStripeClient(inner).create_checkout_session(self.ask())

		self.assertEqual(session.url, "https://shop.test/invoice")
		self.assertEqual(inner.client.payment_intents.asked[0]["description"], "Invoice ZZ-1")

	def test_the_page_is_given_the_public_key_and_nothing_secret(self):
		given = frappe.get_doc("Stripe Gateway Settings").get_checkout_fields()

		self.assertEqual(set(given), {"provider", "publishable_key", "locale", "twint"})
		self.assertTrue(given["publishable_key"].startswith("pk_"))

	def test_a_caller_that_draws_no_form_keeps_stripes_own_page(self):
		request = self.open_request()

		asked = StubStripeClient.created_sessions[-1]
		self.assertNotIn("ui_mode", asked)
		self.assertIn("success_url", asked)
		self.assertFalse(request.order_url.endswith("/cart/checkout"))
		self.assertEqual(get_payment_action(self.quotation.name)["action"], "redirect")

	def test_a_site_without_the_payments_app_reads_no_payment_intent(self):
		self.open_request()
		installed = [app for app in frappe.get_installed_apps() if app != "payments"]
		read = frappe.db.get_value

		def no_such_table(doctype, *args, **kwargs):
			if doctype == "Payment Intent":
				raise AssertionError("Payment Intent read without the payments app")
			return read(doctype, *args, **kwargs)

		with (
			patch.object(frappe, "get_installed_apps", return_value=installed),
			patch.object(frappe.db, "get_value", side_effect=no_such_table),
		):
			self.assertEqual(get_payment_action(self.quotation.name)["action"], "redirect")

	def test_a_payment_typed_in_the_page_is_refunded_by_its_own_name(self):
		request, intents = self.open_in_page()
		intents.payments[request.order_ref].status = "succeeded"

		result = frappe.get_doc("Stripe Gateway Settings").refund_payment(request.order_ref, 5, "CHF")

		self.assertEqual(result.status, "succeeded")
		self.assertEqual(StubStripeClient.created_refunds[-1]["payment_intent"], request.order_ref)

	def test_stripe_lists_the_refunds_of_a_payment(self):
		live = LiveStripeClient("sk_test_x")
		live.client = MagicMock()  # nothing leaves the test
		held = SimpleNamespace(id="re_1", status="succeeded", amount=1250)
		live.client.refunds.list.return_value = SimpleNamespace(data=[held])
		paid = StripeCheckoutSession(id="cs_live_1", payment_intent="pi_1", currency="chf")
		settings = frappe.get_single("Stripe Gateway Settings")

		with (
			patch.object(type(settings), "get_client", return_value=EmbeddedStripeClient(live)),
			patch.object(LiveStripeClient, "retrieve_checkout_session", return_value=paid),
		):
			[refund] = settings.list_refunds("cs_live_1")

		self.assertEqual((refund.refund_id, refund.status, refund.amount), ("re_1", "succeeded", 12.5))
		self.assertEqual(live.client.refunds.list.call_args.args[0]["payment_intent"], "pi_1")


class TestWalleeOnThePage(swiss.SwissGatewayCase):
	def setUp(self):
		super().setUp()
		self.enable_gateway("wallee")
		for target, answer in (
			("_lightbox_javascript_url", LIGHTBOX),
			("_iframe_javascript_url", IFRAME),
			("_payment_method_configurations", METHODS),
		):
			patcher = patch(f"payments.integrations.wallee.api.{target}", return_value=answer)
			patcher.start()
			self.addCleanup(patcher.stop)

	def set_mode(self, provider: str, mode: str):
		if not frappe.db.exists("Wallee Settings", provider):
			frappe.get_doc({"doctype": "Wallee Settings", "provider": provider}).insert(
				ignore_permissions=True
			)
		frappe.db.set_value("Wallee Settings", provider, "payment_mode", mode)

	def action_of(self, mode: str, draws_form: bool = True) -> dict:
		self.set_mode(frappe.get_doc("Wallee Gateway Settings").find_provider(), mode)
		quotation, self.request = self.make_quotation_and_request("Wallee")
		return get_payment_action(quotation.name, draws_form)

	def test_a_lightbox_opens_over_the_checkout(self):
		action = self.action_of("Lightbox")

		self.assertEqual(action["action"], "embed")
		self.assertEqual(action["embed"], {"provider": "wallee", "mode": "lightbox", "script_url": LIGHTBOX})

	def test_an_iframe_is_drawn_in_the_checkout(self):
		action = self.action_of("iFrame")

		transaction = frappe.db.get_value("Payment Intent", self.request.order_ref, "provider_intent_id")
		self.assertEqual(
			action["embed"],
			{
				"provider": "wallee",
				"mode": "iframe",
				"transaction": transaction,
				"script_url": IFRAME,
				"methods": [{"id": 7, "name": "Card"}],
			},
		)

	def test_a_caller_that_draws_no_form_is_sent_to_wallees_page(self):
		self.assertEqual(self.action_of("Lightbox", draws_form=False)["action"], "redirect")

	def test_the_mode_is_the_one_of_the_account_that_takes_the_payment(self):
		"""The payments app has one `Wallee Settings` per account: read as a single, the mode stayed on « Redirect » for good."""
		other = "zz_other_wallee"
		account = {
			"doctype": "Payment Provider",
			"provider_name": other,
			"display_label": other,
			"mode": "test",
		}
		frappe.get_doc(account | {"driver_class": swiss.PROVIDERS["wallee_web"][1]}).insert(
			ignore_permissions=True
		)
		self.set_mode(other, "iFrame")

		self.assertEqual(self.action_of("Redirect")["action"], "redirect")
		self.assertEqual(self.action_of("Lightbox")["embed"]["mode"], "lightbox")

	def test_a_shop_on_redirect_stays_on_redirect(self):
		self.assertEqual(self.action_of("Redirect")["action"], "redirect")

	def test_a_form_wallee_does_not_give_leaves_the_payment_page(self):
		with patch("payments.integrations.wallee.api._lightbox_javascript_url", side_effect=ValueError):
			action = self.action_of("Lightbox")

		self.assertEqual(action["action"], "redirect")


class TestPayrexxOnThePage(swiss.SwissGatewayCase):
	def action_of(self, *methods: str, draws_form: bool = True) -> dict:
		self.enable_gateway("payrexx")
		quotation, self.request = self.make_quotation_and_request("Payrexx")
		with patch.object(PayrexxGateway, "account_methods", return_value=list(methods)):
			return get_payment_action(quotation.name, draws_form)

	def test_its_page_opens_in_the_checkout(self):
		action = self.action_of("visa", "mastercard", "twint", "google-pay")

		self.assertEqual(action["action"], "embed")
		back = confirmation_url(self.request.order_ref)
		self.assertEqual(action["embed"], {"provider": "payrexx", "mode": "page", "returns_to": back})

	def test_a_method_with_a_page_of_its_own_needs_the_whole_window(self):
		"""PayPal, a bank's own page: they refuse to open in a frame."""
		self.assertEqual(self.action_of("visa", "paypal")["action"], "redirect")
		self.assertEqual(self.action_of("visa", "postfinance-efinance")["action"], "redirect")

	def test_paypal_on_a_line_of_its_own_is_not_on_that_page(self):
		with patch("commera.commera_swiss_payments.gateway.is_paypal_line_on", return_value=True):
			self.assertEqual(self.action_of("visa", "paypal")["action"], "embed")

	def test_an_account_that_does_not_say_what_it_takes_keeps_the_whole_window(self):
		self.assertEqual(self.action_of()["action"], "redirect")

	def test_a_caller_that_draws_nothing_is_sent_to_it(self):
		self.assertEqual(self.action_of("visa", draws_form=False)["action"], "redirect")


class TestTwintOnThePage(swiss.SwissGatewayCase):
	def setUp(self):
		super().setUp()
		self.enable_gateway("twint")
		self.driver.next_action = ("display_qr_payload", swiss.QR_PAYLOAD)

	def open_twint(self, draws_form: bool):
		quotation, request = self.make_quotation_and_request("TWINT")
		# The page is asked by its buyer: the dialog's data is theirs alone.
		frappe.set_user(hooks.TestPaymentHookIdempotency.create_shopper_user(self, self.contact_email))
		return request, get_payment_action(quotation.name, draws_form)

	def test_the_bank_apps_are_named_in_the_buyers_language(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "ar"

		_request, action = self.open_twint(draws_form=True)

		names = [app["display_name"] for app in action["embed"]["apps"]]
		self.assertNotIn("Other TWINT", names)
		self.assertIn(f"{frappe._('Other')} TWINT", names)
		self.assertIn("UBS TWINT", names)

	def test_the_code_is_shown_in_a_dialog_of_the_checkout(self):
		from payments.api.intent_access import web_access_token

		request, action = self.open_twint(draws_form=True)

		self.assertEqual(action["action"], "embed")
		embed = action["embed"]
		apps = embed.pop("apps")
		self.assertTrue(apps and all(app["scheme"] and app["display_name"] for app in apps))
		self.assertEqual(
			embed,
			{
				"provider": "twint",
				"intent": request.order_ref,
				"access_token": web_access_token(request.order_ref),
				"pairing_token": "12345",
				"qr_svg": "<svg>zz</svg>",
				"amount_label": money(request.amount, request.currency_code),
				"confirmation_url": confirmation_url(request.name),
			},
		)

	def test_a_caller_that_draws_nothing_keeps_the_code_it_can_show(self):
		_request, action = self.open_twint(draws_form=False)

		self.assertEqual((action["action"], action["pairing_token"]), ("qr", "12345"))


class TestWhoIsGivenAForm(IntegrationTestCase):
	def test_only_the_page_that_says_it_draws_forms(self):
		seen = []

		def open_checkout(*args, **kwargs):
			seen.append(frappe.flags.commera_draws_payment_form)
			return {"order_url": "https://pay.example.test"}

		quotation = frappe._dict(name="QTN-IN-PAGE", custom_delivery_option=None)
		with (
			patch.object(sdk_checkout, "get_checkout_quotation", return_value=quotation),
			patch.object(sdk_checkout, "checkout_payment_start_lock"),
			patch.object(sdk_checkout, "cart_needs_refresh", return_value=False),
			patch.object(sdk_checkout, "open_checkout", open_checkout),
			patch.object(sdk_checkout, "get_payment_action", return_value={}) as action,
		):
			sdk_checkout.start_payment("Stripe", draws_payment_form=True)
			sdk_checkout.start_payment("Stripe")

		self.assertEqual(seen, [True, False])
		self.assertEqual([call.args[1] for call in action.call_args_list], [True, False])
		self.assertFalse(frappe.flags.commera_draws_payment_form)
