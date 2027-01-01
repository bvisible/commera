# Copyright (c) 2026, company@bwhstudios.com and Contributors

from unittest.mock import patch

import frappe
from bwh_payments_core.contract import PaymentGatewayBase
from frappe.model.base_document import get_controller
from frappe.tests import IntegrationTestCase
from frappe.utils import get_url
from frappe.utils.password import get_decrypted_password

from commera.api.admin.integrations import (
	describe_integration,
	get_integration_linked_doctypes,
	get_link_options,
)
from commera.api.admin.payments import get_payment_integrations, save_payment_integration
from commera.api.admin.shipping import get_shipping_integrations  # //// Neoffice
from commera.commera_payment_gateways.connectors import get_available_payment_modes, get_connector_doctypes
from commera.tests.hidden_gateways import register_hidden_gateways  # //// Neoffice
from commera.tests.neoffice_account import forget_neoffice_account  # //// Neoffice
from commera.tests.test_admin_markets import make_user  # //// Neoffice
from commera.tests.test_payment_hooks import patch_app_hooks

SLUG = "razorpay"
GATEWAY = "Razorpay"
SETTINGS_DOCTYPE = "Razorpay Gateway Settings"
KEY_SECRET = "zz-key-secret"
WEBHOOK_SECRET = "zz-webhook-secret"

FULL_CREDENTIALS = {
	"key_id": "rzp_test_zz",
	"key_secret": KEY_SECRET,
	"webhook_secret": WEBHOOK_SECRET,
}

GATEWAY_KEYS = {
	"razorpay": ({"key_id": "rzp_test_zz"}, "key_secret"),
	"paypal": ({"client_id": "zz-paypal-client"}, "client_secret"),  # //// Neoffice
	"stripe": ({"public_key": "pk_test_zz"}, "private_key"),
	"telr": ({"store_id": "12345"}, "auth_key"),
	"tabby": ({"merchant_code": "ZZ_TEST"}, "key_secret"),
	"m_pesa": (
		{
			"consumer_key": "zz_mpesa_key",
			"business_shortcode": "174379",
			"online_passkey": "zz_mpesa_passkey",
		},
		"consumer_secret",
	),
}


BUILT_IN_CARDS = [
	(
		"razorpay",
		"Razorpay",
		"Cards, UPI, netbanking and wallets. India.",
		"https://dashboard.razorpay.com/app/website-app-settings/webhooks",
	),
	("stripe", "Stripe", "Cards and wallets, worldwide.", "https://dashboard.stripe.com/apikeys"),
	(
		"telr",
		"Telr",
		"Cards and local methods across the GCC.",
		"https://telr.com/support/knowledge-base/hosted-payment-page-integration-guide/",
	),
	("tabby", "Tabby", "Buy now, pay later in four instalments. MENA.", "https://docs.tabby.ai/"),
	("m_pesa", "M-Pesa", "Mobile money STK Push. Kenya.", "https://developer.safaricom.co.ke/"),
	# //// Neoffice — the PayPal line, its own card (commera_payment_gateways/paypal)
	(
		"paypal",
		"PayPal",
		"PayPal account or card, through your PayPal business account.",
		"https://developer.paypal.com/dashboard/applications",
	),
	# //// Neoffice — the Swiss gateways of the payments app
	(
		"payrexx",
		"Payrexx",
		"Cards, TWINT and other methods through your Payrexx account.",
		"/app/payrexx-setup-wizard",
	),
	(
		"wallee",
		"Wallee",
		"Cards, TWINT and other methods through your Wallee account.",
		"/app/wallee-setup-wizard",
	),
	("twint", "TWINT", "TWINT directly, with a QR code. Swiss francs only.", "/app/twint-bridge-settings"),
	# //// Neoffice — paying without a gateway (commera_b2b)
	(
		"transfer_before_shipping",
		"Transfer Before Shipping",
		"The order waits until the bank transfer arrives. Nothing ships before.",
		None,
	),
	("on_account", "On Account", "Resellers buy now and pay on their invoice terms.", None),  # //// Neoffice
	# //// Neoffice — an order collected in store, paid there
	(
		"pay_at_pickup",
		"Pay at Pickup",
		"The buyer orders without paying and pays in store, in cash, by card or by TWINT.",
		None,
	),
]
PLUGIN_CONNECTOR_DOCTYPE = "Commera Settings"


class PluginConnector(PaymentGatewayBase):
	label = "Acme Pay"
	description = "A gateway from a plugin app."
	docs_url = "https://acme.example/keys"
	logo = "/assets/acme_pay/logo.svg"


def get_plugin_controller(doctype):
	return PluginConnector if doctype == PLUGIN_CONNECTOR_DOCTYPE else get_controller(doctype)


def get_stored_password(fieldname):
	return get_decrypted_password(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE, fieldname, raise_exception=False)


class TestAdminPaymentIntegrations(IntegrationTestCase):
	def setUp(self):
		# //// Neoffice — upstream's test of a gateway the shop hides
		register_hidden_gateways(self.addCleanup)
		# IntegrationTestCase rolls back once per class, and the Single's cached copy survives rollback.
		self.addCleanup(frappe.clear_document_cache, SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)
		self.addCleanup(frappe.db.rollback)
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)
		# //// Neoffice — these tests type the keys in the shop, which is paid on Neoffice's account where there is one
		forget_neoffice_account()

	def get_card(self, slug=SLUG):
		return next(card for card in get_payment_integrations() if card["slug"] == slug)

	def get_editor_values(self, slug, changes):
		card = self.get_card(slug)
		values = {
			field["fieldname"]: "" if field["is_secret"] else (field["value"] or "")
			for group in card["groups"]
			for field in group["fields"]
		}
		return values | changes

	def get_field(self, card, fieldname):
		for group in card["groups"]:
			for field in group["fields"]:
				if field["fieldname"] == fieldname:
					return field

		self.fail(f"{fieldname} is not on the {card['slug']} card")

	def test_saved_credentials_read_back_without_the_secret(self):
		save_payment_integration(SLUG, 0, FULL_CREDENTIALS)

		card = self.get_card()
		self.assertEqual(self.get_field(card, "key_id")["value"], "rzp_test_zz")
		self.assertEqual(get_stored_password("key_secret"), KEY_SECRET)

		key_secret = self.get_field(card, "key_secret")
		self.assertTrue(key_secret["is_secret"])
		self.assertTrue(key_secret["is_set"])
		self.assertIsNone(key_secret["value"])
		self.assertNotIn(KEY_SECRET, frappe.as_json(card))

	# //// Neoffice — the shop's own admin never holds System Manager: they read the providers, and change none.
	def test_a_shop_admin_reads_the_providers_without_their_settings(self):
		save_payment_integration(SLUG, 0, FULL_CREDENTIALS)
		self.assertFalse(self.get_card()["read_only"])

		with self.set_user(make_user("Commera Admin")):
			card = self.get_card()
			carriers = get_shipping_integrations()

		self.assertTrue(card["read_only"])
		self.assertTrue(card["configured"])
		self.assertEqual(card["groups"], [])
		self.assertIsNone(card["webhook_url"])
		self.assertNotIn("rzp_test_zz", frappe.as_json(card))
		self.assertEqual([(c["read_only"], c["groups"]) for c in carriers], [(True, [])] * len(carriers))

	def test_a_shop_admin_changes_no_provider(self):
		with self.real_role_checks(), self.set_user(make_user("Commera Admin")):
			with self.assertRaises(frappe.PermissionError):
				save_payment_integration(SLUG, 1, FULL_CREDENTIALS)

	def test_a_visitor_and_a_customer_read_no_provider(self):
		for user in ("Guest", make_user()):
			for read in (get_payment_integrations, get_shipping_integrations):
				with self.real_role_checks(), self.set_user(user), self.assertRaises(frappe.PermissionError):
					read()

	def real_role_checks(self):
		"""`frappe.only_for` lets everyone through under tests: ask it as a live site does."""
		return patch.dict(frappe.local.flags, {"in_test": False})

	def test_omitted_secret_keeps_the_stored_one(self):
		save_payment_integration(SLUG, 0, FULL_CREDENTIALS)

		save_payment_integration(SLUG, 0, {"key_id": "rzp_test_edited"})
		self.assertEqual(get_stored_password("key_secret"), KEY_SECRET)

		# The dialog submits an empty box for a secret the owner never opened.
		save_payment_integration(SLUG, 0, {"key_secret": ""})
		self.assertEqual(get_stored_password("key_secret"), KEY_SECRET)

		card = save_payment_integration(SLUG, 0, {"key_secret": None})
		self.assertIn("key_secret", card["missing"])

	def test_enabling_with_a_required_field_blank_throws(self):
		credentials = FULL_CREDENTIALS | {"key_id": None}

		with self.assertRaises(frappe.ValidationError) as raised:
			save_payment_integration(SLUG, 1, credentials)

		self.assertIn("Key ID", str(raised.exception))
		self.assertFalse(frappe.db.get_value("Payment Gateway Profile", GATEWAY, "enabled"))

	def test_enabling_without_a_webhook_secret_is_allowed(self):
		card = save_payment_integration(SLUG, 1, {"key_id": "rzp_test_zz", "key_secret": KEY_SECRET})

		self.assertTrue(card["enabled"])
		self.assertEqual(card["missing"], [])

	def test_reconfiguring_saved_keys_keeps_working(self):
		for slug, (identifier, secret_fieldname) in GATEWAY_KEYS.items():
			with self.subTest(slug):
				settings_doctype = self.get_card(slug)["settings_doctype"]
				self.addCleanup(frappe.clear_document_cache, settings_doctype, settings_doctype)

				save_payment_integration(
					slug, 1, self.get_editor_values(slug, identifier | {secret_fieldname: "first"})
				)
				for secret in ("second", ""):
					card = save_payment_integration(
						slug, 1, self.get_editor_values(slug, {secret_fieldname: secret})
					)
					self.assertTrue(card["enabled"])
					self.assertEqual(card["missing"], [])

				stored = get_decrypted_password(settings_doctype, settings_doctype, secret_fieldname)
				self.assertEqual(stored, "second")
				self.assertNotIn("second", frappe.as_json(self.get_card(slug)))

	def test_stripe_and_tabby_turn_on_without_a_webhook_secret(self):
		for slug in ("stripe", "tabby"):
			with self.subTest(slug):
				identifier, secret_fieldname = GATEWAY_KEYS[slug]
				settings_doctype = self.get_card(slug)["settings_doctype"]
				self.addCleanup(frappe.clear_document_cache, settings_doctype, settings_doctype)

				values = identifier | {secret_fieldname: "zz-secret", "webhook_secret": None}
				card = save_payment_integration(slug, 1, values)

				self.assertTrue(card["enabled"])
				self.assertNotIn("webhook_secret", card["missing"])

	def test_keys_typed_so_far_are_kept_while_the_gateway_is_off(self):
		frappe.db.set_single_value(SETTINGS_DOCTYPE, {"key_id": "", "key_secret": ""})
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)

		card = save_payment_integration(SLUG, 0, {"key_id": "rzp_test_partial"})

		self.assertFalse(card["enabled"])
		self.assertEqual(card["missing"], ["key_secret"])
		self.assertEqual(self.get_field(card, "key_id")["value"], "rzp_test_partial")

	def test_the_editor_offers_the_shop_pages_for_blank_return_urls(self):
		custom_failure_url = "https://shop.example/payment-failed"
		frappe.db.set_single_value(
			SETTINGS_DOCTYPE, {"success_url": "", "failure_url": custom_failure_url, "cancelled_url": ""}
		)
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)

		card = self.get_card()

		self.assertEqual(
			self.get_field(card, "success_url")["value"], get_url("/account/orders/confirmation")
		)
		self.assertEqual(self.get_field(card, "cancelled_url")["value"], get_url("/cart/checkout"))
		self.assertEqual(self.get_field(card, "failure_url")["value"], custom_failure_url)
		self.assertFalse(frappe.db.get_single_value(SETTINGS_DOCTYPE, "success_url"))

	def test_unknown_fieldname_throws(self):
		with self.assertRaises(frappe.ValidationError) as raised:
			save_payment_integration(SLUG, 0, {"secret_handshake": "x"})

		self.assertIn("secret_handshake", str(raised.exception))

	def test_enabling_switches_on_the_profile_and_the_payment_mode(self):
		card = save_payment_integration(SLUG, 1, FULL_CREDENTIALS)

		self.assertTrue(card["enabled"])
		self.assertTrue(card["configured"])
		self.assertEqual(card["missing"], [])

		profile = frappe.db.get_value(
			"Payment Gateway Profile", GATEWAY, ["gateway_settings", "enabled"], as_dict=True
		)
		self.assertEqual(profile.gateway_settings, SETTINGS_DOCTYPE)
		self.assertTrue(profile.enabled)
		self.assertTrue(frappe.db.get_single_value(SETTINGS_DOCTYPE, "enabled"))
		self.assertTrue(frappe.db.get_value("Mode of Payment", GATEWAY, "enabled"))
		self.assertIn(GATEWAY, get_available_payment_modes())

	def test_the_enabled_gateways_are_cached_for_every_server_process(self):
		self.assertNotIn(GATEWAY, get_available_payment_modes())
		cache_key = "commera.commera_payment_gateways.connectors._get_enabled_payment_modes"
		self.assertTrue(frappe.cache.get_keys(cache_key))

		save_payment_integration(SLUG, 1, FULL_CREDENTIALS)
		self.assertIn(GATEWAY, get_available_payment_modes())

	def test_enabling_fills_the_empty_return_urls_with_the_shop_pages(self):
		custom_failure_url = "https://shop.example/payment-failed"
		frappe.db.set_single_value(
			SETTINGS_DOCTYPE, {"success_url": "", "failure_url": custom_failure_url, "cancelled_url": ""}
		)
		frappe.clear_document_cache(SETTINGS_DOCTYPE, SETTINGS_DOCTYPE)

		save_payment_integration(SLUG, 1, FULL_CREDENTIALS)

		settings = frappe.get_single(SETTINGS_DOCTYPE)
		self.assertEqual(settings.success_url, get_url("/account/orders/confirmation"))
		self.assertEqual(settings.cancelled_url, get_url("/cart/checkout"))
		self.assertEqual(settings.failure_url, custom_failure_url)
		self.assertTrue(settings.success_url.startswith(("http://", "https://")))

	def test_enabling_telr_fills_its_own_return_url_fields(self):
		telr = "Telr Gateway Settings"
		self.addCleanup(frappe.clear_document_cache, telr, telr)
		frappe.db.set_single_value(telr, {"authorised_url": "", "declined_url": "", "cancelled_url": ""})
		frappe.clear_document_cache(telr, telr)

		save_payment_integration("telr", 1, {"store_id": "12345", "auth_key": "zz-telr-auth-key"})

		settings = frappe.get_single(telr)
		self.assertEqual(settings.authorised_url, get_url("/account/orders/confirmation"))
		self.assertEqual(settings.declined_url, get_url("/cart/checkout"))
		self.assertEqual(settings.cancelled_url, get_url("/cart/checkout"))

	def test_enabling_mpesa_fills_callback_url_and_generates_webhook_secret(self):
		mpesa = "Mpesa Gateway Settings"
		self.addCleanup(frappe.clear_document_cache, mpesa, mpesa)
		frappe.db.set_single_value(mpesa, {"callback_url": "", "success_url": "", "webhook_secret": ""})
		frappe.clear_document_cache(mpesa, mpesa)

		save_payment_integration(
			"m_pesa",
			1,
			{
				"consumer_key": "zz_mpesa_key",
				"consumer_secret": "zz_mpesa_secret",
				"online_passkey": "zz_mpesa_passkey",
				"business_shortcode": "174379",
				"test_mode": 1,
			},
		)

		settings = frappe.get_single(mpesa)
		self.assertEqual(settings.success_url, get_url("/account/orders/confirmation"))
		self.assertEqual(
			settings.callback_url,
			get_url("/api/method/commera.commera_payment_gateways.api.handle_webhook?gateway=M-Pesa"),
		)
		self.assertTrue(get_decrypted_password(mpesa, mpesa, "webhook_secret"))

	def test_mpesa_settings_validate_generates_secret_and_guards_callback_url(self):
		mpesa = "Mpesa Gateway Settings"
		self.addCleanup(frappe.clear_document_cache, mpesa, mpesa)
		settings = frappe.get_single(mpesa)
		settings.update(
			{
				"enabled": 1,
				"consumer_key": "zz_mpesa_key",
				"consumer_secret": "zz_mpesa_secret",
				"online_passkey": "zz_mpesa_passkey",
				"business_shortcode": "174379",
				"test_mode": 1,
				"webhook_secret": "",
				"callback_url": "https://shop.example/api/method/commera.commera_payment_gateways.api.handle_webhook?gateway=M-Pesa",
			}
		)
		settings.save()
		self.assertTrue(get_decrypted_password(mpesa, mpesa, "webhook_secret"))

		settings.callback_url = "ftp://shop.example/hook"
		with self.assertRaises(frappe.ValidationError):
			settings.save()

		settings.callback_url = "https://shop.example/hook?gateway=M-Pesa&token=stale"
		with self.assertRaises(frappe.ValidationError):
			settings.save()

		settings.test_mode = 0
		settings.business_shortcode = "600123"
		settings.callback_url = "http://shop.example/hook?gateway=M-Pesa"
		with self.assertRaises(frappe.ValidationError):
			settings.save()

	def test_disabling_switches_both_off_without_deleting(self):
		save_payment_integration(SLUG, 1, FULL_CREDENTIALS)

		card = save_payment_integration(SLUG, 0, {})

		self.assertFalse(card["enabled"])
		self.assertTrue(card["configured"])
		self.assertFalse(frappe.db.get_value("Payment Gateway Profile", GATEWAY, "enabled"))
		self.assertFalse(frappe.db.get_single_value(SETTINGS_DOCTYPE, "enabled"))
		self.assertTrue(frappe.db.exists("Payment Gateway Profile", GATEWAY))
		self.assertTrue(frappe.db.exists("Mode of Payment", GATEWAY))
		self.assertNotIn(GATEWAY, get_available_payment_modes())

	def test_every_registered_gateway_is_described(self):
		cards = get_payment_integrations()

		# //// Neoffice — the Swiss gateways too; they are called back on the payments app, so they show no address
		swiss = ["payrexx", "wallee", "twint"]
		offline = ["transfer_before_shipping", "on_account", "pay_at_pickup"]
		# //// Neoffice — and the PayPal line
		expected = ["razorpay", "stripe", "telr", "tabby", "m_pesa", "paypal", *swiss, *offline]
		# //// Neoffice — here and below: they stand where the merchant put them, no longer in the registry's order
		self.assertCountEqual([card["slug"] for card in cards], expected)
		for card in cards:
			self.assertTrue(card["available"], f"{card['slug']} settings doctype is missing")
			# //// Neoffice — the Swiss and offline methods have no webhook of their own
			if card["slug"] in (*swiss, *offline):
				self.assertIsNone(card["webhook_url"])
				continue
			# //// Neoffice — Stripe is connected on Neoffice's own page: its card holds no key and no address to copy
			if card.get("connection"):
				self.assertEqual((card["slug"], card["groups"], card["webhook_url"]), ("stripe", [], None))
				continue
			fields = [field for group in card["groups"] for field in group["fields"]]
			field_map = {field["fieldname"]: field for field in fields}
			# //// Neoffice — saving PayPal's keys adds the webhook there (register_webhook), so its card has no
			# address to copy, no webhook field to fill and no empty section.
			if card["slug"] == "paypal":
				self.assertIsNone(card["webhook_url"])
				self.assertFalse([name for name in field_map if "webhook" in name or "callback" in name])
				self.assertTrue(all(group["fields"] for group in card["groups"]))
			elif "callback_url" in field_map:
				self.assertIsNone(card["webhook_url"])
				self.assertTrue(field_map["callback_url"]["value"].endswith(f"gateway={card['label']}"))
			else:
				self.assertTrue(card["webhook_url"].endswith(f"gateway={card['label']}"))
			self.assertTrue(card["groups"])
			self.assertNotIn("enabled", field_map)

	def test_the_cards_come_from_the_connector_classes_in_registry_order(self):
		cards = get_payment_integrations()

		self.assertCountEqual(  # //// Neoffice — see above
			[(card["slug"], card["label"], card["blurb"], card["docs_url"]) for card in cards],
			BUILT_IN_CARDS,
		)
		self.assertEqual([card["logo"] for card in cards], [None] * len(BUILT_IN_CARDS))

	def test_a_connector_from_a_plugin_app_gets_a_card(self):
		patch_app_hooks(
			self,
			{"commera_hooks": {"payment_connectors": [*get_connector_doctypes(), PLUGIN_CONNECTOR_DOCTYPE]}},
		)

		with patch("commera.plugins.providers.get_controller", get_plugin_controller):
			cards = get_payment_integrations()

		# //// Neoffice — see above
		self.assertCountEqual(
			[card["slug"] for card in cards], [*(card[0] for card in BUILT_IN_CARDS), "acme_pay"]
		)
		plugin_card = next(card for card in cards if card["slug"] == "acme_pay")
		self.assertEqual(plugin_card["slug"], "acme_pay")
		self.assertEqual(plugin_card["label"], "Acme Pay")
		self.assertEqual(plugin_card["blurb"], "A gateway from a plugin app.")
		self.assertEqual(plugin_card["docs_url"], "https://acme.example/keys")
		self.assertEqual(plugin_card["logo"], "/assets/acme_pay/logo.svg")
		self.assertTrue(plugin_card["available"])
		self.assertTrue(plugin_card["webhook_url"].endswith("gateway=Acme Pay"))

	def test_a_gateway_whose_app_is_gone_is_reported_unavailable(self):
		card = describe_integration(
			{
				"kind": "payment",
				"slug": "gone",
				"label": "Gone",
				"blurb": "Uninstalled provider.",
				"settings_doctype": "ZZ Missing Gateway Settings",
				"profile_doctype": "Payment Gateway Profile",
				"profile_settings_fieldname": "gateway_settings",
			}
		)

		self.assertFalse(card["available"])
		self.assertFalse(card["enabled"])
		self.assertEqual(card["groups"], [])


class TestIntegrationLinkPicker(IntegrationTestCase):
	"""A carrier quotes from its own pickup Address, so that field has to be pickable."""

	def setUp(self):
		# //// Neoffice — upstream's test of a gateway the shop hides
		register_hidden_gateways(self.addCleanup)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")

	def test_the_picker_covers_every_doctype_a_provider_setting_links_to(self):
		# Address is what makes a live rate possible at all: no origin, no quote.
		self.assertIn("Address", get_integration_linked_doctypes())

	def test_the_picker_searches_a_doctype_a_provider_links_to(self):
		options = get_link_options("Currency", search_text="INR")

		self.assertIn("INR", [option["value"] for option in options])

	def test_the_picker_refuses_a_doctype_no_provider_links_to(self):
		# Otherwise the whitelisted picker reads any doctype the session can see.
		self.assertRaises(frappe.ValidationError, get_link_options, "User")
