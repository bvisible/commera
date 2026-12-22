# //// Neoffice — added file (no upstream equivalent). What the shop admin's Payments screen reads and writes for the
# //// seven methods it lists, played by the shop admin (Commera Admin) as a live site asks the roles.
"""The Payments screen: the seven methods in order, the two methods without a provider written by the
shop's admin, a value that does not exist refused, a text read back as it was typed."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin.payments import get_payment_integrations, save_payment_integration
from commera.tests.test_admin_markets import make_user

SEVEN = [
	"stripe",
	"paypal",
	"payrexx",
	"wallee",
	"twint",
	"transfer_before_shipping",
	"on_account",
]
TRANSFER = "Transfer Before Shipping Payment Settings"


class TestPaymentsScreenMethods(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.clear_document_cache, TRANSFER, TRANSFER)

	def real_role_checks(self):
		"""`frappe.only_for` lets everyone through under tests: ask it as a live site does."""
		return patch.dict(frappe.local.flags, {"in_test": False})

	def cards(self):
		with self.real_role_checks(), self.set_user(make_user("Commera Admin")):
			return get_payment_integrations()

	def test_the_screen_lists_the_seven_methods_in_order(self):
		self.assertEqual([card["slug"] for card in self.cards()], SEVEN)

	def test_a_customer_group_or_terms_that_do_not_exist_are_refused(self):
		for field in ("only_customer_group", "payment_terms_template"):
			with self.real_role_checks(), self.set_user(make_user("Commera Admin")):
				with self.assertRaises(frappe.LinkValidationError):
					save_payment_integration("on_account", 0, {field: "zz-does-not-exist"})

	def test_a_shop_admin_writes_no_gateway_even_without_a_change(self):
		for slug in ("payrexx", "wallee", "twint", "stripe", "paypal"):
			with self.real_role_checks(), self.set_user(make_user("Commera Admin")):
				with self.assertRaises(frappe.PermissionError):
					save_payment_integration(slug, 1, {})

	# Seen on osiris on 22.12.2026: a text that held a tag (« <b>x</b> ») was sanitized as HTML and its « & » stored as
	# « &amp; ». The bank details are plain text, escaped once where they are shown: Frappe's filter has no part in it.
	def test_the_bank_details_read_back_as_typed(self):
		typed = "Banque <b>Café</b> « é » _%'\" & 😀"
		with self.real_role_checks(), self.set_user(make_user("Commera Admin")):
			save_payment_integration("transfer_before_shipping", 0, {"instructions": typed})
			card = next(c for c in get_payment_integrations() if c["slug"] == "transfer_before_shipping")
		value = next(
			f["value"] for g in card["groups"] for f in g["fields"] if f["fieldname"] == "instructions"
		)
		self.assertEqual(value, typed)

	def test_the_bank_details_are_escaped_once_where_the_buyer_reads_them(self):
		typed = "Banque <b>Café</b> & Cie"
		fact = {"label": "Payment", "title": "Transfer", "detail": typed}
		on_paper = "{% import 'commera/templates/print/macros.html' as ui %}{{ ui.fact(fact.label, fact.title, fact.detail) }}"
		in_mail = "{% import 'commera/templates/emails/commera_macros.html' as mail %}{{ mail.fact_columns([fact]) }}"
		for template in (on_paper, in_mail):
			shown = frappe.render_template(template, {"fact": fact})
			self.assertIn("Banque &lt;b&gt;Café&lt;/b&gt; &amp; Cie", shown)
			self.assertNotIn("&amp;amp;", shown)
			self.assertNotIn("<b>Café", shown)
