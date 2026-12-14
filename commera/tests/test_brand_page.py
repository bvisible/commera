# //// Neoffice — added file (no upstream equivalent)
"""A listing narrowed to one brand is that brand's page: its name, logo and text, behind its key."""

import re
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.localization.routing import localize_request

KEY = {"commera_brand_pages": 1}
LOGO = "/files/brand-page-test.png"
TEXT = "Outdoor gear since 1990."


class IntegrationTestBrandPage(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.brand = self.make_brand("Brand Page", "<p>Outdoor gear <b>since 1990</b>.</p>", LOGO)

	def make_brand(self, label, description="", image=""):
		brand = frappe.get_doc(
			{
				"doctype": "Brand",
				"brand": f"{label} {frappe.generate_hash(length=6)}",
				"description": description,
				"image": image,
			}
		).insert()
		return brand.name

	def shop_page(self, **query):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path="/products", query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		return get_response_content(frappe.local.request.path)

	def test_the_listing_of_one_brand_shows_its_name_logo_and_text(self):
		with patch.dict(frappe.local.conf, KEY):
			html = self.shop_page(brands=self.brand)

		self.assertIn(f"<bdi>{self.brand}</bdi></h1>", html)
		# The picture is served resized: the address names the file, not the file alone.
		self.assertRegex(html, r'<img[^>]+src="[^"]*brand-page-test[^"]*"')
		self.assertIn(f">{TEXT}</p>", html)

	def test_search_engines_read_the_brands_own_text(self):
		with patch.dict(frappe.local.conf, KEY):
			html = self.shop_page(brands=self.brand)

		self.assertIn(f'name="description" content="{TEXT}"', html)

	def test_without_the_key_the_listing_is_unchanged(self):
		html = self.shop_page(brands=self.brand)

		self.assertNotIn("brand-page-test.png", html)
		self.assertNotIn(TEXT, html)
		self.assertNotIn(f"<bdi>{self.brand}</bdi></h1>", html)

	def test_two_brands_are_not_a_brand_page(self):
		other = self.make_brand("Other Brand")
		with patch.dict(frappe.local.conf, KEY):
			html = self.shop_page(brands=f"{self.brand},{other}")

		self.assertNotIn(TEXT, html)
		self.assertNotIn(f"<bdi>{self.brand}</bdi></h1>", html)

	def test_a_private_logo_is_not_shown(self):
		# A visitor cannot fetch a private file: the picture would be broken.
		frappe.db.set_value("Brand", self.brand, "image", "/private/files/brand-page-test.png")
		with patch.dict(frappe.local.conf, KEY):
			html = self.shop_page(brands=self.brand)

		self.assertNotIn("brand-page-test.png", html)

	def test_the_logo_is_sized_by_the_themes_stylesheet(self):
		# The stylesheet is committed already built: a class it does not hold draws nothing.
		app = Path(frappe.get_app_path("commera"))
		template = (app / "themes/commera_standard/sections/main_collection.html").read_text()
		css = (app / "public/themes/commera_standard/tailwind.output.css").read_text()
		classes = re.search(r'<img class="([^"]*)" src="\{\{ brand\.logo', template).group(1).split()

		def is_drawn(name):
			selector = "." + re.sub(r"([^-\w])", r"\\\1", name)
			return re.search(re.escape(selector) + r"(?![-\w\\])", css)

		self.assertEqual(sorted(name for name in classes if not is_drawn(name)), [])
