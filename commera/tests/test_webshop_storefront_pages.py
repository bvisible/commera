# //// Neoffice — added file (no upstream equivalent)

# What the default theme shows for a product on request and for a size on backorder, and nothing more when the keys are off.

import frappe

from commera import sdk, seo
from commera.sdk import catalog
from commera.shop_themes.render import render_themed_template
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.utils import get_product_list
from commera.webshop_catalog.fields import install_fields


def render_section(product):
	section = frappe._dict(
		id="main_product",
		blocks=[],
		editor_attributes="",
		settings=frappe._dict(thumbnail_position="bottom", show_quantity=1, show_rating=1, show_wishlist=1),
	)
	context = {
		"product": product,
		"section": section,
		"theme": frappe._dict(card_image_fit="Fit", show_vendor=1),
		"breadcrumb_links": [],
		"in_wishlist": False,
		"commera": sdk,
	}
	return render_themed_template("theme://sections/main_product.html", context)


def render_price(product):
	template = '{% from "components/macros/price.html" import price %}{{ price(product) }}'
	return render_themed_template(template, {"product": product, "commera": sdk})


class StorefrontPageCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("price_on_request", "backorder")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		frappe.db.set_value("Commera Settings", None, "contact_email", "shop@example.test")
		frappe.db.set_value("Commera Settings", None, "contact_phone", "+41 21 000 00 00")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.first, self.second = self.size_item_codes

	def get_product(self):
		return catalog.get_product(self.variant.route)


class TestPriceOnRequestPage(StorefrontPageCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Item", self.first, "custom_price_on_request", 1)
		frappe.db.set_value("Item", self.second, "custom_price_on_request", 1)

	def test_the_page_says_price_on_request_and_offers_the_contact_details(self):
		with keys_on("price_on_request"):
			html = render_section(self.get_product())

		self.assertIn(">Price on request</p>", html)
		self.assertIn("mailto:shop@example.test", html)
		self.assertIn("tel:+41 21 000 00 00", html)
		self.assertNotIn("add_to_cart()", html)  # neither the buttons nor the sticky bar of a phone
		self.assertNotIn("calculated at checkout", html)  # there is nothing to check out

	def test_a_page_on_request_can_still_be_saved_for_later(self):
		with keys_on("price_on_request"):
			html = render_section(self.get_product())

		self.assertIn('@click="toggle_wishlist()"', html)

	def test_with_the_key_off_the_page_is_the_page_it_was(self):
		html = render_section(self.get_product())

		self.assertNotIn(">Price on request</p>", html)
		self.assertNotIn('"price_on_request": true', html)
		self.assertNotIn("mailto:shop@example.test", html)
		self.assertIn("add_to_cart()", html)

	def test_the_card_price_line_says_it(self):
		cards = get_product_list(product_list=[self.variant.name])

		with keys_on("price_on_request"):
			card = catalog.get_product_cards(cards)[0]
			html = render_price(card)

		self.assertIn("Price on request", html)
		self.assertNotIn("Unavailable", html)

	def test_the_card_price_line_is_unchanged_with_the_key_off(self):
		cards = get_product_list(product_list=[self.variant.name])

		html = render_price(catalog.get_product_cards(cards)[0])

		self.assertIn("Unavailable", html)


class TestBackorderPage(StorefrontPageCase):
	def setUp(self):
		super().setUp()
		self.set_price(self.first, 10)
		self.set_price(self.second, 10)
		frappe.db.set_value("Item", self.first, "custom_on_backorder", 1)

	def test_the_size_on_backorder_is_flagged_in_the_page_data(self):
		with keys_on("backorder"):
			html = render_section(self.get_product())

		self.assertIn('"backorder": true', html)
		self.assertIn("On backorder", html)

	def test_with_the_key_off_no_size_is_flagged(self):
		html = render_section(self.get_product())

		self.assertNotIn('"backorder": true', html)

	def test_search_engines_are_told_a_size_is_on_backorder(self):
		size = {"available": True, "backorder": True}
		in_stock = {"available": True}

		self.assertEqual(seo.with_schema_availability(size)["availability"], "https://schema.org/BackOrder")
		self.assertEqual(seo.with_schema_availability(in_stock)["availability"], "https://schema.org/InStock")
