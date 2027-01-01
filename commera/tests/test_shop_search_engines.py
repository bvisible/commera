# //// Neoffice — added file (no upstream equivalent): what search engines are told about a shop beside a website.
from unittest.mock import patch
from urllib.parse import parse_qsl

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import get_url, set_request
from frappe.www.sitemap import get_public_pages_from_doctypes

from commera import old_addresses, site_sitemap
from commera.discovery import seo
from commera.discovery.robots import setup_robots_txt
from commera.tests.guest_gate_support import get_page_of_the_shop
from commera.www import sitemap, sitemap_segment

SITE_PAGE = "zz-shop-seo-page"


class SearchEngineCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)


class TestListingSeo(SearchEngineCase):
	def listing(self, query="", handle=None):
		set_request(method="GET", path="/products", query_string=query)
		frappe.local.form_dict = frappe._dict(parse_qsl(query))
		return seo.build_collection_seo("Shoes" if handle else "", [], handle=handle)

	def test_a_filtered_listing_is_not_indexed_and_names_the_plain_one(self):
		for query in ("colors=Red", "sizes=M", "min=10", "has_discount=1", "sort_by=x", "brands=A%2CB"):
			with self.subTest(query):
				page = self.listing(query)
				self.assertTrue(page["noindex"])
				self.assertEqual(page["url"], get_url("/products"))

	def test_the_plain_listing_a_category_and_a_further_page_are_indexed(self):
		self.assertFalse(self.listing()["noindex"])
		self.assertFalse(self.listing("page=2")["noindex"])
		category = self.listing("category=shoes", handle="shoes")
		self.assertFalse(category["noindex"])
		self.assertEqual(category["url"], get_url("/products?category=shoes"))

	def test_the_listing_of_one_brand_is_a_page_of_its_own(self):
		# the old shop's brand pages lead there
		frappe.get_doc({"doctype": "Brand", "brand": "Zz Brand"}).insert(ignore_if_duplicate=True)

		page = self.listing("brands=Zz+Brand")

		self.assertFalse(page["noindex"])
		self.assertEqual(page["url"], get_url("/products?brands=Zz%20Brand"))
		self.assertIn("Zz Brand", page["title"])

	def test_a_brand_nobody_sells_is_not_a_page_to_index(self):
		# the typed words would otherwise become the title of an indexed page
		page = self.listing("brands=Zz+Nobody+Makes+This")

		self.assertTrue(page["noindex"])
		self.assertEqual(page["url"], get_url("/products"))
		self.assertNotIn("Nobody", page["title"])


class TestRobots(SearchEngineCase):
	def test_the_filters_of_the_listing_are_not_crawled(self):
		frappe.db.set_single_value("Website Settings", "robots_txt", "")

		setup_robots_txt()

		robots = frappe.db.get_single_value("Website Settings", "robots_txt")
		for parameter in ("search", "colors", "sizes", "min", "max", "has_discount", "sort_by"):
			self.assertIn(f"Disallow: /*?*{parameter}=\n", robots)
		# a category and a brand are pages of their own
		self.assertNotIn("*category=", robots)
		self.assertNotIn("brands=", robots)


class TestSitePages(SearchEngineCase):
	def setUp(self):
		super().setUp()
		set_request(method="GET", path="/sitemap.xml")
		frappe.db.delete(old_addresses.DOCTYPE)
		frappe.get_doc(
			{"doctype": "Web Page", "title": SITE_PAGE, "route": SITE_PAGE, "published": 1}
		).insert(ignore_permissions=True)
		get_public_pages_from_doctypes.clear_cache()
		self.addCleanup(get_public_pages_from_doctypes.clear_cache)

	def locations(self):
		frappe.local.form_dict = frappe._dict(seg_type=site_sitemap.SITE_SEGMENT, page="1")
		context = frappe._dict()
		sitemap_segment.get_context(context)
		return [url["loc"] for url in context.urls]

	def test_the_pages_of_the_website_stay_in_the_sitemap(self):
		context = frappe._dict()
		sitemap.get_context(context)

		index = [entry["loc"] for entry in context.sitemaps]
		self.assertIn(get_url(f"/sitemap-{site_sitemap.SITE_SEGMENT}-1.xml"), index)
		self.assertIn(get_url(f"/{SITE_PAGE}"), self.locations())

	def set_published(self, published):
		frappe.db.set_single_value("Commera Settings", "storefront_published", published)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def visit_as_guest(self, path):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.form_dict = frappe._dict()
		return get_page_of_the_shop("Guest", path).status_code

	def test_a_closed_shop_keeps_the_website_in_the_sitemap(self):
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.set_published(0)

		self.assertEqual(self.visit_as_guest("/sitemap.xml"), 200)
		context = frappe._dict()
		sitemap.get_context(context)
		self.assertEqual(
			[entry["loc"] for entry in context.sitemaps],
			[get_url(f"/sitemap-{site_sitemap.SITE_SEGMENT}-1.xml")],
		)
		locations = self.locations()
		self.assertIn(get_url(f"/{SITE_PAGE}"), locations)
		# the home and the other shop addresses answer "coming soon"
		self.assertNotIn(get_url(""), locations)
		frappe.local.form_dict = frappe._dict(seg_type="pages", page="1")
		catalogue = frappe._dict()
		sitemap_segment.get_context(catalogue)
		self.assertEqual(catalogue.urls, [])
		self.assertEqual(self.visit_as_guest("/llms.txt"), 503)

	def test_a_closed_shop_with_no_website_stays_closed(self):
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.set_published(0)

		with patch.object(site_sitemap, "get_site_links", return_value=[]):
			self.assertEqual(self.visit_as_guest("/sitemap.xml"), 503)

	def test_the_pages_of_another_site_are_left_out(self):
		pages = [
			frappe._dict(route=route, neo_website_profile=profile)
			for route, profile in (("a", "other"), ("b", None), ("c", "mine"), ("d", "other"), ("d", ""))
		]
		self.assertEqual(site_sitemap.get_foreign_routes(pages, "mine"), {"a"})

		with patch.object(site_sitemap, "get_other_site_routes", return_value={SITE_PAGE}):
			self.assertNotIn(get_url(f"/{SITE_PAGE}"), self.locations())

	def test_an_old_address_is_not_listed(self):
		old_addresses.remember(SITE_PAGE, "/products")

		self.assertNotIn(get_url(f"/{SITE_PAGE}"), self.locations())

	def test_the_old_shop_index_lists_the_shop_only_once_it_is_open(self):
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.assertEqual(site_sitemap.index_entries(), [])

		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		entries = site_sitemap.index_entries()

		self.assertTrue(all(name.startswith("sitemap-") for name in entries), entries)
		self.assertIn("sitemap-pages-1.xml", entries)
		self.assertNotIn(f"sitemap-{site_sitemap.SITE_SEGMENT}-1.xml", entries)
		self.assertIn("commera.site_sitemap.index_entries", frappe.get_hooks("sitemap_index_entries"))

		with patch.object(site_sitemap, "is_storefront_hidden", return_value=True):
			self.assertEqual(site_sitemap.index_entries(), [], "open, but not to this visitor")
