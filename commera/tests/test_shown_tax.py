# //// Neoffice — added file (no upstream equivalent)
"""What a page says of tax, and the sum it promises a free delivery from, are the cart's: ERPNext's Tax Rules decide both."""

from unittest.mock import patch

import frappe

from commera.commera.doctype.commera_cart.commera_cart import get_session_cart
from commera.customers.party import get_default_customer_group
from commera.discounts.preview import get_preview_quotation
from commera.shipping import free_delivery, shown_total
from commera.storefront.cache import bump_party
from commera.taxes import service
from commera.tests import test_cart_tax_rules
from commera.tests.test_market_taxes import MarketTaxTestCase

FREE_FROM = 92.5


class TestTheTaxAPageShows(MarketTaxTestCase):
	"""The store sells at 80 and leaves its own rate empty, as a shop whose ERP already holds its Tax Rules does."""

	def make_tax_rule(self, template, **conditions):
		# A site with a default customer group writes it on a rule that names none.
		conditions = {"customer_group": "", **conditions}
		return test_cart_tax_rules.TestCartTaxRules.make_tax_rule(self, template, **conditions)

	def setUp(self):
		super().setUp()
		for key in ("taxes_enabled", "default_tax_template", "prices_include_tax"):
			self.set_single("Commera Settings", key, 0 if key == "taxes_enabled" else None)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		frappe.db.delete("Tax Rule", {"tax_type": "Sales"})
		service.bump_tax_caches()
		self.enterContext(patch.object(free_delivery, "get_lowest_start", return_value=FREE_FROM))
		# One rate in this shop: the items of the site at another one have their own tests (test_free_delivery_kept.py).
		self.enterContext(patch.object(shown_total, "get_item_rates", return_value=[]))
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

	def make_group(self) -> str:
		name = f"ZZ Firms {frappe.generate_hash(length=6)}"
		group = frappe.get_doc({"doctype": "Customer Group", "customer_group_name": name})
		self.group = group.insert(ignore_permissions=True).name
		return self.group

	def read_page(self, currency: str) -> tuple[bool, float | None]:
		included = service.get_store_tax_context()["prices_include_tax"]
		return included, free_delivery.get_product_threshold(currency)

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
		self.make_tax_rule(self.make_template(8.1, inclusive=1))
		self.make_tax_rule(self.make_template(8.1), customer_group=self.make_group())

		quotation = self.fill_cart(self.group)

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

	def test_a_buyers_own_rule_goes_before_the_stores_rate(self):
		self.set_single("Commera Settings", "taxes_enabled", 1)
		self.set_single("Commera Settings", "default_tax_template", self.make_template(8.1, inclusive=1))
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.make_tax_rule(self.make_template(2.6, inclusive=1), customer_group=self.make_group())
		service.bump_tax_caches()

		quotation = self.fill_cart(self.group)

		self.assertEqual(self.read_cart(quotation), (True, 94.9))
		self.assertEqual(self.read_page(quotation.currency), (True, 94.9))
		self.assertEqual(self.read_cart(self.fill_cart()), (True, 100))
		frappe.set_user("Guest")
		self.assertEqual(self.read_page(quotation.currency), (True, 100))

	def test_a_visitor_reads_the_rule_of_the_group_their_order_will_join(self):
		"""ERPNext writes the site's default group on a rule that names none, and a visitor's order makes them one of it."""
		self.make_tax_rule(self.make_template(8.1, inclusive=1), customer_group=get_default_customer_group())
		self.make_tax_rule(self.make_template(2.6), customer_group=self.make_group(), priority=9)

		preview = get_preview_quotation([{"item_code": self.item_code, "qty": 1}], user="Guest")

		self.assertEqual(self.read_cart(preview), (True, 100))
		frappe.set_user("Guest")
		self.assertEqual(self.read_page(preview.currency), (True, 100))

	def assert_market_tells(self, rate: float):
		"""In a market beside the store's own, the page tells the tax its cart takes."""
		service.bump_tax_caches()
		self.sign_in_shopper()
		with self.in_market():
			self.add(self.item_code)
			cart = get_session_cart().get_quotation_preview()
			self.assertAlmostEqual(shown_total.get_own_ratio(cart), 1 + rate / 100)
			self.assertAlmostEqual(shown_total.get_shop_ratio(self.company), 1 + rate / 100)
			self.assertTrue(service.get_store_tax_context()["prices_include_tax"])

	def test_another_market_tells_the_companys_default_tax(self):
		self.make_template(5, inclusive=1, is_default=1)

		self.assert_market_tells(5)

	def test_the_rule_of_everybody_goes_before_that_default(self):
		self.make_template(5, inclusive=1, is_default=1)
		self.make_tax_rule(self.make_template(8.1, inclusive=1))

		self.assert_market_tells(8.1)

	def test_a_markets_own_template_goes_before_the_rule_of_everybody(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))
		self.set_market_template(self.make_template(19, inclusive=1))

		self.assert_market_tells(19)

	def test_a_market_that_pays_no_tax_is_not_told_the_stores_rate(self):
		frappe.db.set_value("Sales Taxes and Charges Template", {"company": self.company}, "is_default", 0)
		self.set_single("Commera Settings", "taxes_enabled", 1)
		self.set_single("Commera Settings", "default_tax_template", self.make_template(8.1, inclusive=1))
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		service.bump_tax_caches()
		self.sign_in_shopper()

		self.assertEqual(shown_total.get_shop_ratio(self.company), 1.081)
		with self.in_market():
			self.add(self.item_code)
			cart = get_session_cart().get_quotation_preview()
			self.assertEqual((cart.taxes, shown_total.get_own_ratio(cart)), ([], 1))
			self.assertEqual(shown_total.get_shop_ratio(self.company), 1)
			self.assertFalse(service.get_store_tax_context()["prices_include_tax"])

	def test_only_the_tax_held_in_the_price_is_taken_out(self):
		template = frappe.get_doc("Sales Taxes and Charges Template", self.make_template(8.1, inclusive=1))
		template.append("taxes", {**template.taxes[0].as_dict(), "name": None, "rate": 1})
		template.taxes[1].included_in_print_rate = 0
		template.save(ignore_permissions=True)
		self.make_tax_rule(template.name)

		quotation = self.fill_cart()

		self.assertEqual(self.read_cart(quotation), (False, 100))
		self.assertEqual(self.read_page(quotation.currency), (False, 100))

	def test_a_currency_with_smaller_coins_frees_the_delivery_sooner(self):
		self.make_tax_rule(self.make_template(8.1, inclusive=1))

		with patch.object(free_delivery, "get_step", return_value=0.01):
			quotation = self.fill_cart()
			self.assertEqual(self.read_cart(quotation), (True, 99.99))
			self.assertEqual(self.read_page(quotation.currency), (True, 99.99))

	def test_a_shop_without_a_rule_names_no_tax(self):
		self.assertFalse(service.get_store_tax_context()["prices_include_tax"])
