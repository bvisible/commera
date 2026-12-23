# //// Neoffice — added file (no upstream equivalent). The card is typed on the checkout page.
"""Stripe's embedded form, and Wallee's lightbox or iFrame as `Wallee Settings` says: the payment session tells
the checkout page what to mount. Redirect stays what it was."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from bwh_payments_core.connectors.stripe.base import StripeCheckoutSession
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.tests import IntegrationTestCase

from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
	GATEWAY,
	configure_stripe_gateway,
	remove_stripe_gateway,
)
from commera.commera_payment_gateways.stripe_embedded import API_VERSION, EmbeddedStripeClient
from commera.commera_swiss_payments.actions import get_payment_action, page_draws_forms
from commera.commera_swiss_payments.gateway import confirmation_url
from commera.sdk import checkout as sdk_checkout
from commera.sdk.format import money
from commera.tests import test_payment_hooks as hooks
from commera.tests import test_swiss_payments as swiss

LIGHTBOX = "https://wallee.example.test/lightbox.js"
IFRAME = "https://wallee.example.test/iframe.js"
METHODS = [{"id": 7, "name": "Card"}]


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

	def test_the_card_form_opens_inside_the_checkout(self):
		with page_draws_forms(True):
			request = self.open_request()

		asked = StubStripeClient.created_sessions[-1]
		self.assertEqual(asked["ui_mode"], "embedded")
		self.assertIn("return_url", asked)
		self.assertTrue(request.order_url.endswith("/cart/checkout"))

		def secret(client, session_id):  # the stub has no Stripe behind it
			return f"{session_id}_secret_test"

		with patch.object(EmbeddedStripeClient, "get_client_secret", secret):
			action = get_payment_action(self.quotation.name, draws_form=True)
		self.assertEqual(action["action"], "embed")
		self.assertEqual(
			action["embed"],
			{
				"provider": "stripe",
				"publishable_key": "pk_test_x",
				"client_secret": f"{request.order_ref}_secret_test",
			},
		)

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

	def test_stripe_is_asked_for_a_form_without_the_addresses_of_its_own_page(self):
		live = LiveStripeClient("sk_test_x")
		live.client = MagicMock()  # nothing leaves the test
		live.client.checkout.sessions.create.return_value = SimpleNamespace(id="cs_live_1")
		opened = StripeCheckoutSession(id="cs_live_1", status="open")
		asked = {
			"mode": "payment",
			"success_url": "https://shop.test/done",
			"cancel_url": "https://shop.test",
		}

		with (
			page_draws_forms(True),
			patch.object(LiveStripeClient, "retrieve_checkout_session", return_value=opened),
		):
			session = EmbeddedStripeClient(live).create_checkout_session(asked)

		created = live.client.checkout.sessions.create.call_args
		self.assertEqual(
			created.args[0],
			{"mode": "payment", "ui_mode": "embedded", "return_url": "https://shop.test/done"},
		)
		self.assertEqual(created.kwargs["options"], {"stripe_version": API_VERSION})
		self.assertTrue(session.url.endswith("/cart/checkout"))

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

	def action_of(self, mode: str, draws_form: bool = True) -> dict:
		frappe.db.set_single_value("Wallee Settings", "payment_mode", mode)
		quotation, _request = self.make_quotation_and_request("Wallee")
		return get_payment_action(quotation.name, draws_form)

	def test_a_lightbox_opens_over_the_checkout(self):
		action = self.action_of("Lightbox")

		self.assertEqual(action["action"], "embed")
		self.assertEqual(action["embed"], {"provider": "wallee", "mode": "lightbox", "script_url": LIGHTBOX})

	def test_an_iframe_is_drawn_in_the_checkout(self):
		action = self.action_of("iFrame")

		self.assertEqual(
			action["embed"],
			{"provider": "wallee", "mode": "iframe", "script_url": IFRAME, "methods": METHODS},
		)

	def test_a_caller_that_draws_no_form_is_sent_to_wallees_page(self):
		self.assertEqual(self.action_of("Lightbox", draws_form=False)["action"], "redirect")

	def test_a_shop_on_redirect_stays_on_redirect(self):
		self.assertEqual(self.action_of("Redirect")["action"], "redirect")

	def test_a_form_wallee_does_not_give_leaves_the_payment_page(self):
		with patch("payments.integrations.wallee.api._lightbox_javascript_url", side_effect=ValueError):
			action = self.action_of("Lightbox")

		self.assertEqual(action["action"], "redirect")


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
