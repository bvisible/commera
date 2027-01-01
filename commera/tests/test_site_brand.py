# //// Neoffice — added file (no upstream equivalent)
"""The shop wears the brand chosen in the Builder's Appearance screen, and keeps its own look when none was chosen."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.shop_themes import jinja_helpers, site_brand
from commera.storefront import branding

CONFIG = "Website Header Footer Config"


@unittest.skipUnless("builder" in frappe.get_installed_apps(), "the brand is the Builder's")
class TestSiteBrand(IntegrationTestCase):
	def setUp(self):
		self.config = frappe.new_doc(CONFIG)
		self.config.logo_type = "Image"
		chrome = patch("builder.hf_utils.header_footer.get_header_footer_config", return_value=self.config)
		chrome.start()
		self.addCleanup(chrome.stop)
		self.addCleanup(self.forget)
		self.forget()

	def forget(self):
		if cache := getattr(frappe.local, "request_cache", None):
			cache.clear()

	def test_a_site_without_a_brand_leaves_the_shop_as_it_is(self):
		self.assertIsNone(site_brand.get_css())
		self.assertNotIn("site-brand", str(jinja_helpers.format_shop_theme_css()))

	def test_any_choice_of_the_merchant_is_a_brand(self):
		for field, value in (
			("primary_color", "#0a5c8c"),
			("body_font", "DM Sans"),
			("radius_style", "Sharp"),
		):
			with self.subTest(field):
				config = frappe.new_doc(CONFIG)
				config.set(field, value)
				self.assertTrue(site_brand.is_chosen(config))

	def test_the_brand_of_the_site_comes_before_the_themes(self):
		self.config.update({"body_font": "DM Sans", "radius_style": "Rounded"})
		theme = frappe._dict(font="Lora", brand_color="#ff0000")
		with patch.object(jinja_helpers, "get_shop_theme_settings", return_value=theme):
			css = str(jinja_helpers.format_shop_theme_css())
		self.assertIn("--theme-font:var(--body-font)", css)
		self.assertIn("--theme-brand-color:var(--btn-primary)", css)
		self.assertIn("--corner-scale:1.5", css)
		self.assertNotIn("#ff0000", css)

	def test_a_font_of_the_theme_is_never_asked_of_google(self):
		sheet = "/files/builder_fonts/lora.css"
		with patch("builder.hosted_fonts.chrome_stylesheets", return_value=[sheet]):
			links = str(site_brand.get_font_links({"font": "Lora"}))
		self.assertEqual(links, f'<link rel="stylesheet" href="{sheet}">')
		self.assertEqual(str(site_brand.get_font_links({})), "")

	def test_the_shop_signs_with_the_logo_of_the_site(self):
		self.config.logo_image = "/files/zz-site-logo.png"
		self.assertEqual(branding.get_configured_brand_assets()["logo"], "/files/zz-site-logo.png")

	def test_the_mark_of_neoffice_is_nobodys_logo(self):
		for logo in (
			{"type": "Image", "image": "/assets/neoffice_theme/images/neoffice_logo.svg"},
			{"type": "Text"},
		):
			with patch.object(type(self.config), "get_logo_data", return_value=logo):
				self.assertEqual(site_brand.get_logo(), "")

	def test_no_page_of_the_shop_links_google_fonts(self):
		with open(frappe.get_app_path("commera", "themes/commera_standard/components/base.html")) as page:
			self.assertNotIn('href="https://fonts.g', page.read())
