# //// Neoffice — added file (no upstream equivalent): the reviews of a product, read and written on its page.
import os

import frappe

from commera.shop_themes.tests import test_commera_standard_catalog as theme_pages
from commera.tests.test_product_details import ProductDetailPriceTestCase


class TestThemeReviews(ProductDetailPriceTestCase):
	render_page = theme_pages.IntegrationTestCommeraStandardCatalog.render
	restore_locals = theme_pages.IntegrationTestCommeraStandardCatalog.restore_locals

	def setUp(self):
		super().setUp()
		self.saved_request = getattr(frappe.local, "request", None)
		self.saved_form_dict = frappe.local.form_dict
		self.saved_lang = frappe.local.lang
		self.addCleanup(self.restore_locals)
		self.addCleanup(frappe.set_user, "Administrator")
		self.theme_context = {
			"theme_name": theme_pages.STARTER,
			"theme_type": "Sections",
			"names": [theme_pages.STARTER],
			"dirs": [theme_pages.STARTER_DIR],
			"apps": {theme_pages.STARTER: "commera"},
			"settings_doctype": None,
		}
		frappe.db.delete("Theme Layout", {"theme": theme_pages.STARTER})
		self.route = self.make_priced_variant("REVIEWED", default_rate=40)
		self.variant = frappe.db.get_value("Style Attribute Variant", {"route": self.route})

	def review(self, comment, published):
		review = frappe.new_doc("Product Review")
		review.variant = self.variant
		review.item_style = frappe.db.get_value("Style Attribute Variant", self.variant, "item_style")
		review.rating = 4
		review.review_title = f"Title of {comment}"
		review.comment = comment
		review.is_published = published
		review.insert(ignore_permissions=True)

	def page(self):
		status, html = self.render_page(
			"pages/products/details.html", f"/en/products/{self.route}", route=self.route
		)
		self.assertEqual(status, 200)
		return html

	def test_the_page_carries_the_published_reviews_only(self):
		self.review(f"Sturdy {self.suffix}", published=1)
		frappe.set_user("Guest")

		html = self.page()

		self.assertIn('id="reviews"', html)
		self.assertIn("neo_reviews(", html)
		self.assertIn(f"Sturdy {self.suffix}", html)
		self.assertIn("Customer Reviews", html)
		# The rating beside the price leads to them.
		self.assertIn('href="#reviews"', html)

	def test_a_review_waiting_for_the_shop_is_not_in_the_page_a_visitor_reads(self):
		self.review(f"Unchecked {self.suffix}", published=0)
		frappe.set_user("Guest")

		self.assertNotIn(f"Unchecked {self.suffix}", self.page())

	def test_a_visitor_is_asked_to_sign_in_before_writing(self):
		frappe.set_user("Guest")

		html = self.page()

		self.assertIn("No reviews yet.", html)
		self.assertIn("Sign in to write a review", html)
		# Signing in from here brings the customer back to the product.
		self.assertIn("$dispatch('open-auth', { redirect: window.location.pathname })", html)
		self.assertNotIn("Submit Review", html)

	def test_a_signed_in_customer_gets_the_form(self):
		html = self.page()

		self.assertIn("Write a review", html)
		self.assertIn("Submit Review", html)
		self.assertNotIn("Sign in to write a review", html)

	def test_the_merchant_can_switch_the_reviews_off(self):
		schema = frappe.parse_json(self.read_section("main_product.json"))
		setting = next(s for s in schema["settings"] if s["id"] == "show_reviews")

		self.assertEqual((setting["type"], setting["default"]), ("checkbox", True))
		self.assertIn("section.settings.show_reviews", self.read_section("main_product.html"))

	def read_section(self, name):
		with open(os.path.join(theme_pages.STARTER_DIR, "sections", name)) as section:
			return section.read()
