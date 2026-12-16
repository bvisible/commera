# //// Neoffice — added file (no upstream equivalent)

# The shop's list as the merchant set it: what is out of stock left out from the start, the next page loaded
# on scroll, and so many products a page.

import frappe

from commera.tests.test_legacy_title_readers import render_page
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.themes.commera_standard.pages.products import list as shop_page
from commera.webshop_catalog.fields import install_fields


class TestShopListOptions(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		self.set_option("custom_in_stock_by_default", 0)
		self.set_option("custom_infinite_scroll", 0)

	def set_option(self, fieldname, value):
		frappe.db.set_single_value("Commera Settings", fieldname, value)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def open_list(self, **form):
		frappe.local.form_dict = frappe._dict(form)
		return shop_page.get_context(frappe._dict())

	def get_chip(self, context, label):
		return next((chip for chip in context.chips if chip["label"] == label), None)

	def test_the_list_opens_on_what_is_in_stock_when_the_shop_says_so(self):
		self.set_option("custom_in_stock_by_default", 1)

		context = self.open_list()

		self.assertTrue(context.selected.in_stock)
		self.assertIn("in_stock=0", self.get_chip(context, "In stock")["url"])
		self.assertIn("in_stock=0", context.reset_url)

	def test_a_shopper_who_asks_for_everything_keeps_it_on_the_next_page(self):
		self.set_option("custom_in_stock_by_default", 1)

		context = self.open_list(in_stock="0")

		self.assertFalse(context.selected.in_stock)
		self.assertIsNone(self.get_chip(context, "In stock"))
		self.assertIn("in_stock=0", context.page_url(2))

	def test_the_stock_box_stays_unticked_while_the_shop_does_not_ask_for_it(self):
		context = self.open_list()

		self.assertFalse(context.selected.in_stock)
		self.assertNotIn("in_stock", context.page_url(2))
		self.assertNotIn("in_stock", context.reset_url)

	def test_an_unticked_box_is_sent_when_the_shop_ticks_it_by_itself(self):
		self.assertNotIn('data-unticked="0"', render_page(self, "/products"))

		self.set_option("custom_in_stock_by_default", 1)

		self.assertIn('data-unticked="0"', render_page(self, "/products"))

	def test_the_list_holds_as_many_products_a_page_as_the_settings_say(self):
		self.set_option("products_per_page", "12")

		self.assertEqual(self.open_list().listing["page_size"], 12)

	def test_the_next_page_is_loaded_on_scroll_only_when_the_shop_asks_for_it(self):
		self.assertNotIn("data-infinite-scroll", render_page(self, "/products"))

		self.set_option("custom_infinite_scroll", 1)

		self.assertIn("data-infinite-scroll", render_page(self, "/products"))
