# //// Neoffice — added file (no upstream equivalent): an address the shop used to serve leads to what replaced it.
import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera import old_addresses


class TestOldAddresses(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete(old_addresses.DOCTYPE)
		self.addCleanup(frappe.db.rollback)

	def visit(self, path, query=""):
		set_request(method="GET", path=path, query_string=query)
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
