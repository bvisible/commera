# //// Neoffice — added file (no upstream equivalent): an address the shop used to serve leads to what replaced it.
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_url, set_request
from frappe.website.serve import get_response

from commera import old_addresses
from commera.tests.test_market_card_prices import CardPriceTestCase


class TestOldAddresses(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(old_addresses.DOCTYPE)
		self.addCleanup(frappe.db.rollback)

	def add(self, source, target):
		"""A redirect as a website manager types it."""
		return frappe.get_doc({"doctype": old_addresses.DOCTYPE, "source": source, "target": target}).insert()

	def visit(self, path, query="", method="GET"):
		set_request(method=method, path=path, query_string=query)
		frappe.local.form_dict = frappe._dict()
		response = get_response()
		return response.status_code, response.headers.get("Location")

	def test_an_old_product_address_answers_for_good(self):
		old_addresses.remember("products/shirts/blue-shirt-8gcji", "/products/blue-shirt")

		self.assertEqual(self.visit("/products/shirts/blue-shirt-8gcji"), (301, "/products/blue-shirt"))

	def test_an_address_nobody_recorded_is_left_alone(self):
		status, location = self.visit("/products/never-existed-zz")

		self.assertEqual(status, 404)
		self.assertIsNone(location)

	def test_the_old_google_feed_keeps_its_token(self):
		self.assertIsNone(self.visit("/feeds/google.xml", "token=abc123")[1], "nothing moves until recorded")
		old_addresses.remember("feeds/google.xml", "/feeds/google-merchant.xml")

		self.assertEqual(
			self.visit("/feeds/google.xml", "token=abc123"),
			(301, "/feeds/google-merchant.xml?token=abc123"),
		)

	def test_the_old_listing_keeps_what_was_searched_and_the_brand(self):
		self.assertIsNone(self.visit("/all-products")[1], "nothing moves until recorded")
		old_addresses.remember("all-products", "/products")

		self.assertEqual(self.visit("/all-products"), (301, "/products"))
		self.assertEqual(self.visit("/all-products", "search=coat"), (301, "/products?search=coat"))
		self.assertEqual(
			self.visit("/all-products", "field_filters=%7B%22brand%22%3A%5B%22Zz+Brand%22%5D%7D"),
			(301, "/products?brands=Zz+Brand"),
		)

	def test_an_address_never_leads_to_itself_nor_through_another(self):
		old_addresses.remember("products/first", "/products/second")
		old_addresses.remember("products/second", "/products/third")
		self.assertEqual(old_addresses.get_recorded("products/first"), "/products/third")

		# renamed back: the address in use stops being an old one
		old_addresses.remember("products/third", "/products/first")
		self.assertIsNone(old_addresses.get_recorded("products/first"))
		self.assertEqual(old_addresses.get_recorded("products/second"), "/products/first")
		self.assertEqual(old_addresses.get_recorded("products/third"), "/products/first")

		old_addresses.remember("products/first", "/products/first")
		self.assertIsNone(old_addresses.get_recorded("products/first"))

	def test_a_published_page_that_changes_its_address_records_the_old_one(self):
		page = frappe._dict(doctype="Style Attribute Variant", route="new-route", is_published=1)
		before = frappe._dict(route="old-route", is_published=1)
		page.get_doc_before_save = lambda: before

		old_addresses.record_route_change(page)

		self.assertEqual(old_addresses.get_recorded("products/old-route"), "/products/new-route")

	def test_the_listing_itself_is_never_redirected(self):
		# a default ERPNext group lives at "products": sending the listing to itself would loop
		old_addresses.remember("products", "/products?category=products")
		old_addresses.remember("products", "/products/blue-shirt")

		self.assertIsNone(old_addresses.get_recorded("products"))

	def test_a_published_page_takes_its_address_back(self):
		old_addresses.remember("products/reused", "/products/other")
		page = frappe._dict(doctype="Style Attribute Variant", route="reused", is_published=1)
		page.get_doc_before_save = lambda: None

		old_addresses.record_route_change(page)

		self.assertIsNone(old_addresses.get_recorded("products/reused"))

	def test_a_recorded_address_is_no_longer_a_cached_404(self):
		frappe.cache.hset("website_404", "http://shop/products/gone-zz", True)

		old_addresses.remember("products/gone-zz", "/products")

		self.assertIsNone(frappe.cache.hget("website_404", "http://shop/products/gone-zz"))

	def test_a_post_never_hides_the_address_from_the_next_reader(self):
		# outside developer mode Frappe remembers a 404 by address, before any renderer is asked
		old_addresses.remember("zz-old/posted", "/products")
		self.addCleanup(frappe.cache.delete_value, "website_404")

		with patch.dict(frappe.flags, {"force_website_cache": True}):
			self.visit("/zz-old/posted", method="POST")
			self.assertEqual(self.visit("/zz-old/posted"), (301, "/products"))

	def test_what_is_typed_is_made_a_path(self):
		typed = self.add(" zz-old/shirt/ ", "  contact ")
		full = self.add(get_url("/zz-old/full"), "https://example.com/elsewhere")

		self.assertEqual((typed.source, typed.target), ("zz-old/shirt", "/contact"))
		self.assertEqual((full.source, full.target), ("zz-old/full", "https://example.com/elsewhere"))

	def test_a_redirect_that_would_go_in_circles_is_refused(self):
		self.add("zz-b", "/zz-c")

		for source, target in (("zz-a", "/zz-a"), ("zz-c", "/zz-b?x=1")):
			with self.subTest(source):
				self.assertRaises(frappe.ValidationError, self.add, source, target)

	def test_the_addresses_the_system_needs_are_never_redirected(self):
		for source in ("login", "app", "app/todo", "api/method/ping", "assets/x", "update-password"):
			with self.subTest(source):
				self.assertRaises(frappe.ValidationError, self.add, source, "/contact")

	def test_a_query_in_the_old_address_or_a_line_break_is_refused(self):
		for source, target in (("zz-old?id=3", "/contact"), ("zz-old/x", "/contact\nSet-Cookie: a=b")):
			with self.subTest(source):
				self.assertRaises(frappe.ValidationError, self.add, source, target)

	def test_a_brand_filter_that_is_not_a_list_is_ignored(self):
		old_addresses.remember("all-products", "/products")

		self.assertEqual(
			self.visit("/all-products", "field_filters=%7B%22brand%22%3A5%7D"), (301, "/products")
		)

	def test_the_same_old_address_twice_is_refused_in_words(self):
		self.add("zz-old/twice", "/contact")

		with self.assertRaisesRegex(frappe.ValidationError, "already leads"):
			self.add("zz-old/twice", "/products")

	def test_the_list_names_each_row_by_its_old_address(self):
		meta = frappe.get_meta(old_addresses.DOCTYPE)

		self.assertEqual(meta.title_field, "source")
		self.assertTrue(meta.show_title_field_in_link)

	def test_the_shops_own_admin_keeps_the_redirects(self):
		for ptype in ("read", "write", "create", "delete"):
			with self.subTest(ptype):
				roles = {
					rule.role
					for rule in frappe.get_meta(old_addresses.DOCTYPE).permissions
					if rule.get(ptype)
				}
				self.assertIn("Commera Admin", roles)

	def test_the_desk_finds_the_module_icons(self):
		# Frappe 15 puts "/assets/" before the path itself, Frappe 16 takes it whole
		prefix = "" if int(frappe.__version__.split(".")[0]) >= 16 else "/assets/"
		for path in frappe.get_hooks("app_include_icons", app_name="commera"):
			self.assertTrue((prefix + path).startswith("/assets/commera/"), prefix + path)


class TestThePagesThatLeave(CardPriceTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(old_addresses.DOCTYPE)
		self.kept, _codes = self.make_product("KEPT", {"M": (80, None)})
		self.gone, gone_codes = self.make_product("GONE", {"M": (80, None)})
		# the products of these tests are pages of one product: this one is another
		frappe.db.set_value("Style Attribute Variant", self.gone, "item_style", gone_codes["M"])
		self.kept_address, self.gone_address = map(self.address, (self.kept, self.gone))
		old_addresses.remember("shirts/gone", self.gone_address)
		old_addresses.remember("shirts/kept", self.kept_address)

	@staticmethod
	def address(page):
		return "/products/" + frappe.db.get_value("Style Attribute Variant", page, "route")

	def delete(self, page):
		frappe.delete_doc("Style Attribute Variant", page, force=True)

	def test_a_deleted_page_takes_the_addresses_that_led_to_it(self):
		self.delete(self.gone)

		self.assertIsNone(old_addresses.get_recorded("shirts/gone"))
		self.assertEqual(old_addresses.get_recorded("shirts/kept"), self.kept_address)

	def test_a_page_taken_off_sale_keeps_them(self):
		page = frappe.get_doc("Style Attribute Variant", self.gone)
		page.is_published = 0
		page.save()

		self.assertEqual(old_addresses.get_recorded("shirts/gone"), self.gone_address)

	def test_what_leads_elsewhere_stays_whatever_page_leaves(self):
		typed = {
			"zz-out": "https://example.com/shirt",
			"zz-sale": "/products?category=sale",
			"zz-us": "/about",
		}
		for source, target in typed.items():
			frappe.get_doc({"doctype": old_addresses.DOCTYPE, "source": source, "target": target}).insert()

		self.delete(self.gone)

		self.assertEqual({source: old_addresses.get_recorded(source) for source in typed}, typed)

	def test_a_deleted_colour_leads_to_another_page_of_its_product(self):
		product = frappe.db.get_value("Style Attribute Variant", self.kept, "item_style")
		frappe.db.set_value("Style Attribute Variant", self.gone, "item_style", product)

		self.delete(self.gone)

		for source in ("shirts/gone", self.gone_address):
			self.assertEqual(old_addresses.get_recorded(source), self.kept_address)
