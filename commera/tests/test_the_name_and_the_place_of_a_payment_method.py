# //// Neoffice — added file (no upstream equivalent)
"""A buyer reads « Credit card », not « Stripe »: each method has a name the merchant can change, and stands where they put it."""

from unittest.mock import patch

import frappe
from frappe import _
from frappe.tests import IntegrationTestCase

from commera.api.admin import payments
from commera.api.admin.neo_payment_order import save_payment_order
from commera.commera_b2b import method_display
from commera.commera_b2b.method_rules import write_method_rules
from commera.commera_b2b.offline import ACCOUNT, PICKUP, TRANSFER, describe_method, get_method_name
from commera.commera_payment_gateways import neoffice_stripe
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE, get_available_payment_modes
from commera.commera_swiss_payments.gateway import PayrexxGateway
from commera.orders.payments import describe_payment_method
from commera.tests.test_admin_markets import make_user

SETTINGS = {
	"stripe": "Stripe Gateway Settings",
	"paypal": "PayPal Gateway Settings",
	"transfer_before_shipping": "Transfer Before Shipping Payment Settings",
	"on_account": "On Account Payment Settings",
	"pay_at_pickup": "Pay at Pickup Payment Settings",
}


class PaymentMethodDisplayCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)  # each test starts from what the site has
		self.admin = make_user("Commera Admin")
		for settings_doctype in SETTINGS.values():
			self.forget(settings_doctype)
			self.addCleanup(frappe.clear_document_cache, settings_doctype, settings_doctype)
		# No method is connected, whatever the site has: each test turns on the ones it is about.
		for label in frappe.get_all(PROFILE_DOCTYPE, pluck="name"):
			frappe.db.delete(PROFILE_DOCTYPE, {"name": label})
			frappe.clear_document_cache(PROFILE_DOCTYPE, label)
		# Whatever the site's own Stripe account takes, a test answers for itself.
		patcher = patch.object(neoffice_stripe, "find_twint", return_value=None)
		patcher.start()
		self.addCleanup(patcher.stop)

	def forget(self, settings_doctype: str):
		write_method_rules(settings_doctype, {"name": "", "position": 0})

	def save(self, slug: str, rules: dict, user=None) -> dict:
		with self.set_user(user or self.admin):
			return payments.save_payment_method_rules(slug, rules)

	def turn_on(self, *labels):
		"""Those methods and no other, whatever the site has on."""
		frappe.db.set_value(PROFILE_DOCTYPE, {"name": ("is", "set")}, "enabled", 0)
		for label in labels:
			if frappe.db.exists(PROFILE_DOCTYPE, label):
				frappe.db.set_value(PROFILE_DOCTYPE, label, "enabled", 1)
				continue
			settings_doctype = payments.get_payment_integration(frappe.scrub(label))["settings_doctype"]
			profile = {
				"doctype": PROFILE_DOCTYPE,
				"name": label,
				"enabled": 1,
				"gateway_settings": settings_doctype,
			}
			doc = frappe.get_doc(profile)
			doc.flags.name_set = True
			doc.db_insert()
			frappe.clear_document_cache(PROFILE_DOCTYPE, label)
			self.addCleanup(frappe.clear_document_cache, PROFILE_DOCTYPE, label)
		get_available_payment_modes.clear_cache()
		self.addCleanup(get_available_payment_modes.clear_cache)


class TestTheNameOfAMethod(PaymentMethodDisplayCase):
	def test_a_buyer_pays_by_credit_card_not_by_stripe(self):
		self.assertEqual(get_method_name("Stripe"), _("Credit Card"))
		self.assertEqual(get_method_name("PayPal"), "PayPal")
		self.assertEqual(get_method_name(ACCOUNT), _("On Account"))
		self.assertEqual(get_method_name(None), "")

	def name_of(
		self, gateway: str, *payrexx_takes: str, stripe_takes_twint: bool = False, own_line: bool = False
	):
		frappe.local.request_cache.clear()
		self.addCleanup(frappe.local.request_cache.clear)
		with (
			patch.object(neoffice_stripe, "find_twint", return_value=stripe_takes_twint),
			patch.object(neoffice_stripe, "is_profile_on", return_value=own_line),
			patch.object(PayrexxGateway, "account_methods", return_value=list(payrexx_takes)),
		):
			return get_method_name(gateway)

	def test_twint_is_named_where_a_buyer_finds_it_once(self):
		card, both = _("Credit Card"), _("Credit card or TWINT")

		self.assertEqual(self.name_of("Stripe"), card)
		self.assertEqual(self.name_of("Stripe", stripe_takes_twint=True), both)
		self.assertEqual(self.name_of("Payrexx", "visa", "twint"), both)
		self.assertEqual(self.name_of("Payrexx", "visa", "twint", own_line=True), card)

	def test_a_name_promises_only_what_the_account_takes(self):
		self.assertEqual(self.name_of("Payrexx", "visa", "mastercard"), _("Credit Card"))
		self.assertEqual(self.name_of("Payrexx", "twint"), "TWINT")
		self.assertEqual(self.name_of("Payrexx", "postfinance-efinance"), _("Online payment"))
		self.assertEqual(self.name_of("Payrexx"), _("Credit Card"))
		self.assertEqual(self.name_of("Wallee"), _("Credit Card"))

	def test_an_order_paid_by_a_method_that_is_gone_is_still_read(self):
		self.turn_on("Stripe")
		frappe.db.set_value(PROFILE_DOCTYPE, "Stripe", "gateway_settings", "ZZ Gone Settings")
		frappe.clear_document_cache(PROFILE_DOCTYPE, "Stripe")
		self.addCleanup(frappe.clear_document_cache, PROFILE_DOCTYPE, "Stripe")

		self.assertEqual(self.name_of("Stripe"), _("Credit Card"))

	def test_the_merchant_names_every_method(self):
		for slug, settings_doctype in SETTINGS.items():
			label = payments.get_payment_integration(slug)["label"]
			with self.subTest(method=label):
				self.turn_on(label)
				saved = self.save(slug, {"name": f"ZZ {slug}"})

				self.assertEqual(saved["name"], f"ZZ {slug}")
				self.assertEqual(get_method_name(label), f"ZZ {slug}")
				self.assertEqual(describe_method(label, None)["title"], f"ZZ {slug}")
				self.assertEqual(describe_payment_method(label), f"ZZ {slug}")
				self.assertTrue(saved["first_name"])
				self.forget(settings_doctype)

	def test_the_button_says_pay_only_where_something_is_paid_now(self):
		"""A transfer and an invoice are paid later: « Pay CHF 47 » had a buyer look for where to pay."""
		for method, later in {
			TRANSFER: True,
			ACCOUNT: True,
			PICKUP: True,
			"Stripe": False,
			"TWINT": False,
		}.items():
			self.assertEqual(describe_method(method, None)["is_paid_later"], later, method)

	def test_a_name_taken_away_gives_ours_back(self):
		self.turn_on("Stripe")
		self.save("stripe", {"name": "ZZ Carte"})

		saved = self.save("stripe", {"name": "   "})

		self.assertEqual((saved["name"], saved["first_name"]), ("", _("Credit Card")))
		self.assertEqual(get_method_name("Stripe"), _("Credit Card"))

	def test_a_name_is_plain_words(self):
		self.turn_on("Stripe")
		saved = self.save("stripe", {"name": " <b>Carte</b>  de crédit\n"})

		self.assertEqual(saved["name"], "Carte de crédit")
		with self.assertRaises(frappe.ValidationError):
			self.save("stripe", {"name": "x" * (method_display.NAME_LENGTH + 1)})
		self.assertEqual(get_method_name("Stripe"), "Carte de crédit")

	def test_a_buyer_reads_it_on_the_checkout(self):
		from commera.sdk import checkout

		self.turn_on("Stripe", TRANSFER)
		self.save("stripe", {"name": "ZZ Carte"})
		with (
			patch.object(checkout, "get_checkout_payment_methods", return_value=["Stripe", TRANSFER, "COD"]),
			patch.object(checkout, "get_open_checkout", return_value=None),
			patch.object(checkout, "get_open_cart_quotation_meta", return_value=None, create=True),
		):
			shown = {method["id"]: method["title"] for method in checkout.list_payment_methods()}

		self.assertEqual(shown["Stripe"], "ZZ Carte")
		self.assertEqual(shown["COD"], _("Cash on Delivery"))
		self.assertTrue(shown[TRANSFER])


class TestThePlaceOfAMethod(PaymentMethodDisplayCase):
	def order(self, *slugs, user=None):
		with self.set_user(user or self.admin):
			return save_payment_order(list(slugs))

	def test_what_is_paid_at_once_stands_first_until_the_merchant_says_otherwise(self):
		methods = [PICKUP, ACCOUNT, "PayPal", TRANSFER, "TWINT", "Stripe"]

		self.assertEqual(
			method_display.put_in_order(methods), ["Stripe", "PayPal", "TWINT", TRANSFER, ACCOUNT, PICKUP]
		)

	def test_the_merchant_puts_them_in_his_order_for_the_buyer_and_on_his_own_screen(self):
		self.turn_on("Stripe", "PayPal", TRANSFER)
		self.assertEqual(get_available_payment_modes(), ["Stripe", "PayPal", TRANSFER])

		self.order("transfer_before_shipping", "paypal", "stripe")

		self.assertEqual(get_available_payment_modes(), [TRANSFER, "PayPal", "Stripe"])
		with self.set_user(self.admin):
			cards = [card["slug"] for card in payments.get_payment_integrations()]
		self.assertEqual(cards[:3], ["transfer_before_shipping", "paypal", "stripe"])

	def test_a_method_nobody_connected_yet_keeps_the_place_it_was_given(self):
		self.turn_on("Stripe")
		frappe.db.delete(PROFILE_DOCTYPE, {"name": "PayPal"})

		self.order("paypal", "stripe")

		with self.set_user(self.admin):
			cards = [card["slug"] for card in payments.get_payment_integrations()]
		self.assertEqual(cards[:2], ["paypal", "stripe"])

	def test_a_method_that_came_since_stands_after_them(self):
		self.turn_on("Stripe", TRANSFER, ACCOUNT)
		self.order("on_account", "transfer_before_shipping")

		self.assertEqual(
			method_display.put_in_order(["Stripe", TRANSFER, ACCOUNT]), [ACCOUNT, TRANSFER, "Stripe"]
		)

	def test_nobody_else_puts_them_in_order(self):
		for user in ("Guest", make_user()):
			with patch.dict(frappe.local.flags, {"in_test": False}):
				self.assertRaises(frappe.PermissionError, self.order, "stripe", user=user)
