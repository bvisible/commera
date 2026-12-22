# //// Neoffice — added file (no upstream equivalent)
"""What a page says of tax, and the sum it promises a free delivery from, are the cart's: ERPNext's Tax Rules decide both."""

from unittest.mock import patch

import frappe

from commera.commera_ecommerce.doctype.commera_cart.commera_cart import get_session_cart
from commera.shipping import free_delivery
from commera.storefront_cache import bump_party
from commera.taxes import service
from commera.tests import test_cart_tax_rules
from commera.tests.test_market_taxes import MarketTaxTestCase

FREE_FROM = 92.5


class TestTheTaxAPageShows(MarketTaxTestCase):
	"""The store sells at 80 and leaves its own rate empty, as a shop whose ERP already holds its Tax Rules does."""

	make_tax_rule = test_cart_tax_rules.TestCartTaxRules.make_tax_rule

	def setUp(self):
		super().setUp()
		for key in ("taxes_enabled", "default_tax_template", "prices_include_tax"):
			self.set_single("Commera Settings", key, 0 if key == "taxes_enabled" else None)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		frappe.db.delete("Tax Rule", {"tax_type": "Sales"})
		service.bump_tax_caches()
		self.enterContext(
			patch.object(free_delivery, "get_lowest_start", side_effect=lambda *_args: (FREE_FROM, False))
		)
		# The sum is written in coins of the currency: those of the franc here, whatever the site sells in.
		self.enterContext(patch.object(free_delivery, "get_step", return_value=0.05))

	def fill_cart(self, group: str | None = None):
		"""What the cart page prices, for a new shopper; `group` makes them a known buyer of that group."""
		self.sign_in_shopper()
		if group:
			self.make_buyer(frappe.session.user, group)
		self.add(self.item_code)
		return get_session_cart().get_quotation_preview()

	def make_buyer(self, user: str, group: str):
		buyer = {
			"doctype": "Customer",
			"customer_name": f"ZZ Firm {frappe.generate_hash(length=6)}",
			"customer_group": group,
			"territory": frappe.db.get_value("Territory", {"is_group": 0}),
			"portal_users": [{"user": user}],
		}
		frappe.get_doc(buyer).insert(ignore_permissions=True)
		bump_party()

	def read_page(self, currency: str) -> tuple[bool, float | None]:
		included = service.get_store_tax_context()["prices_include_tax"]
		return included, free_delivery.get_product_threshold(self.item_code, currency)

	def read_cart(self, quotation) -> tuple[bool, float | None]:
		included = bool(quotation.taxes) and all(row.included_in_print_rate for row in quotation.taxes)
		return included, free_delivery.get_cart_free_delivery(quotation)["free_delivery_above"]

	def test_a_rule_that_holds_the_tax_inside_the_price_is_told_as_such(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))

		quotation = self.fill_cart()

		self.assertEqual(quotation.grand_total, 80)
		self.assertEqual(self.read_cart(quotation), (True, 100))
		self.assertEqual(self.read_page(quotation.currency), (True, 100))

	def test_a_rule_that_adds_the_tax_at_the_end_is_told_as_such(self):
		self.make_tax_rule(self.make_template(8.1))

		quotation = self.fill_cart()

		self.assertEqual(self.read_cart(quotation), (False, FREE_FROM))
		self.assertEqual(self.read_page(quotation.currency), (False, FREE_FROM))

	def test_a_visitor_reads_the_rule_of_everybody(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))
		currency = self.fill_cart().currency
		frappe.set_user("Guest")

		self.assertEqual(self.read_page(currency), (True, 100))

	def test_a_buyer_whose_group_pays_the_tax_on_top_reads_it(self):
		# ERPNext reads no group for a visitor: the priority alone keeps the rule of everybody first for them.
		self.make_tax_rule(self.make_template(8.1, inclusive=1), priority=2)
		group = {
			"doctype": "Customer Group",
			"customer_group_name": f"ZZ Firms {frappe.generate_hash(length=6)}",
		}
		group = frappe.get_doc(group).insert(ignore_permissions=True).name
		self.make_tax_rule(self.make_template(8.1), customer_group=group)

		quotation = self.fill_cart(group)

		self.assertEqual(self.read_cart(quotation), (False, FREE_FROM))
		self.assertEqual(self.read_page(quotation.currency), (False, FREE_FROM))
		frappe.set_user("Guest")
		self.assertEqual(self.read_page(quotation.currency), (True, 100))

	def test_the_price_basis_of_the_settings_still_decides(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))
		self.set_single("Commera Settings", "prices_include_tax", "No")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		service.bump_tax_caches()

		quotation = self.fill_cart()

		self.assertEqual(self.read_cart(quotation), (False, FREE_FROM))
		self.assertEqual(self.read_page(quotation.currency), (False, FREE_FROM))

	def test_another_market_is_not_judged_by_the_stores_rules(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))

		with self.in_market():
			self.assertFalse(service.get_store_tax_context()["prices_include_tax"])

	def test_a_currency_with_smaller_coins_frees_the_delivery_sooner(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))

		with patch.object(free_delivery, "get_step", return_value=0.01):
			quotation = self.fill_cart()
			self.assertEqual(self.read_cart(quotation), (True, 99.99))
			self.assertEqual(self.read_page(quotation.currency), (True, 99.99))

	def test_a_shop_without_a_rule_names_no_tax(self):
		self.assertFalse(service.get_store_tax_context()["prices_include_tax"])
