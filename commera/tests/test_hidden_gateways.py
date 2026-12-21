# //// Neoffice — added file (no upstream equivalent). The gateways the shop does not offer, and two words of the shop.
"""Razorpay, Telr, Tabby and M-Pesa keep their code but are never offered; « On Account » reads « Sur facture »."""

from pathlib import Path

import frappe
from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase

from commera.api.admin.payments import get_payment_registry
from commera.commera_payment_gateways.connectors import (
	clear_available_payment_modes,
	get_available_payment_modes,
	get_connector_doctypes,
)
from commera.tests.test_payment_hooks import patch_app_hooks

HIDDEN = {
	"Razorpay": "Razorpay Gateway Settings",
	"Telr": "Telr Gateway Settings",
	"Tabby": "Tabby Gateway Settings",
	"M-Pesa": "Mpesa Gateway Settings",
}
OFFERED = {
	"Stripe Gateway Settings",
	"Payrexx Gateway Settings",
	"Wallee Gateway Settings",
	"Twint Gateway Settings",
	"Transfer Before Shipping Payment Settings",
	"On Account Payment Settings",
}


def read_catalogue(language: str) -> dict[str, str]:
	with Path(frappe.get_app_path("commera", "locale", f"{language}.po")).open("rb") as handle:
		catalogue = read_po(handle)
	return {message.id: message.string for message in catalogue if message.id and isinstance(message.id, str)}


class TestHiddenGateways(IntegrationTestCase):
	def test_none_of_the_four_is_a_registered_connector(self):
		self.assertFalse(set(HIDDEN.values()) & set(get_connector_doctypes()))
		self.assertFalse(
			{"razorpay", "telr", "tabby", "m_pesa"} & {entry["slug"] for entry in get_payment_registry()}
		)
		self.assertLessEqual(OFFERED, set(get_connector_doctypes()))

	def test_a_profile_left_switched_on_is_never_offered(self):
		self.addCleanup(clear_available_payment_modes)
		for name, settings_doctype in HIDDEN.items():
			if not frappe.db.exists("Payment Gateway Profile", name):
				frappe.get_doc(
					{"doctype": "Payment Gateway Profile", "name": name, "gateway_settings": settings_doctype}
				).db_insert()
			frappe.db.set_value(
				"Payment Gateway Profile", name, {"gateway_settings": settings_doctype, "enabled": 1}
			)
		clear_available_payment_modes()

		self.assertFalse(set(HIDDEN) & set(get_available_payment_modes()))

	def test_the_product_page_calls_no_tabby_script(self):
		html = frappe.render_template(
			"{% from 'templates/macros/tabby-promo.html' import tabby %}{{ tabby(price=100) }}", {}
		)

		self.assertNotIn("tabby.ai", html)


class TestShopWords(IntegrationTestCase):
	def test_on_account_reads_as_an_invoice_in_french_and_italian(self):
		french, italian = read_catalogue("fr"), read_catalogue("it")

		self.assertEqual(french["On Account"], "Sur facture")
		self.assertFalse([text for text in french.values() if "sur compte" in str(text).lower()])
		for source in ("On Account", "On Account Payment Settings", "Payable on account"):
			with self.subTest(source=source):
				self.assertNotIn("credito", str(italian[source]).lower())

	def test_the_checkout_settings_are_not_named_like_the_payments(self):
		self.assertEqual(read_catalogue("fr")["Checkout flow"], "Tunnel de commande")

	def test_a_plugin_stand_in_that_replaces_the_hooks_leaves_the_enabled_gateways_offered(self):
		self.addCleanup(clear_available_payment_modes)
		name = "ZZ Stand-in Gateway"
		if not frappe.db.exists("Payment Gateway Profile", name):
			frappe.get_doc(
				{
					"doctype": "Payment Gateway Profile",
					"name": name,
					"gateway_settings": "Stripe Gateway Settings",
				}
			).db_insert()
		frappe.db.set_value("Payment Gateway Profile", name, {"enabled": 1})
		patch_app_hooks(self, {"commera_hooks": {"cart_fees": []}})
		clear_available_payment_modes()

		self.assertIn(name, get_available_payment_modes())
