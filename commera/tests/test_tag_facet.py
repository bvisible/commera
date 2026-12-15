# //// Neoffice — added file (no upstream equivalent)
"""The shop list's tags facet: the tags (étiquettes) a product page carries, on the page itself, on its
Item, on the Item of one of its sizes or on its Website Item, behind `commera_tag_facet`."""

import re

import frappe
from frappe.desk.doctype.tag.tag import add_tag
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.storefront_cache import bump_epochs
from commera.tests import webshop_stand_ins
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on

PRODUCT = "Style Attribute Variant"
DOMAINS = ("catalog", "shop", "prices", "stock")


class TagCase(IsolatedOnboarding):
	"""Two published products: `self.variant` (a first template) and `self.second` (another one)."""

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.second_template = self.make_item_template()
		self.second_size = self.make_size_item("S", self.second_template)
		self.second = self.make_style_attribute_variant({"S": self.second_size}, self.second_template)
		for page, item_codes in ((self.variant, self.size_item_codes), (self.second, [self.second_size])):
			for item_code in item_codes:
				self.set_price(item_code, 10)
			frappe.db.set_value(PRODUCT, page.name, "is_published", 1)
		self.summer = f"Summer {self.suffix}"
		self.sale = f"Sale {self.suffix}"
		self.refresh()
		self.addCleanup(self.refresh)

	def refresh(self):
		bump_epochs(*DOMAINS, immediate=True)

	def tag(self, tag, doctype, name):
		add_tag(tag, doctype, name)
		self.refresh()

	def get_tags(self, **arguments):
		"""{tag: count} of the tags facet of a list read, `None` when the read has none."""
		with keys_on("tag_facet", "stock_filter"):
			facets = catalog.list_products(page_size=1, **arguments)["facets"]
		if "tags" not in facets:
			return None
		return {facet["value"]: facet["count"] for facet in facets["tags"]}

	def get_listed(self, **arguments):
		with keys_on("tag_facet", "stock_filter"):
			page = catalog.list_products(page_size=48, **arguments)
		return {card["id"] for card in page["products"]}


class TestTagsFacet(TagCase):
	def test_a_tag_on_the_product_page_is_offered_with_its_count(self):
		self.tag(self.summer, PRODUCT, self.variant.name)

		self.assertEqual(self.get_tags()[self.summer], 1)

	def test_a_tag_on_the_item_of_a_page_counts_for_the_page(self):
		self.tag(self.sale, "Item", self.second_template)

		self.assertEqual(self.get_tags()[self.sale], 1)
		self.assertEqual(self.get_listed(tags=[self.sale]), {self.second.name})

	def test_a_tag_on_the_item_of_a_size_counts_for_its_page(self):
		self.tag(self.sale, "Item", self.second_size)

		self.assertEqual(self.get_tags()[self.sale], 1)
		self.assertEqual(self.get_listed(tags=[self.sale]), {self.second.name})

	def test_two_sizes_with_the_same_tag_count_their_page_once(self):
		for item_code in self.size_item_codes:
			self.tag(self.summer, "Item", item_code)

		self.assertEqual(self.get_tags()[self.summer], 1)

	def test_a_tag_that_reaches_a_page_twice_counts_it_once(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.summer, "Item", self.variant.item_style)

		self.assertEqual(self.get_tags()[self.summer], 1)

	def test_choosing_tags_keeps_the_pages_that_carry_any_of_them(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.sale, PRODUCT, self.second.name)

		self.assertEqual(self.get_listed(tags=[self.summer]), {self.variant.name})
		self.assertEqual(
			self.get_listed(tags=[self.summer, self.sale]), {self.variant.name, self.second.name}
		)

	def test_the_facet_of_a_chosen_tag_still_offers_the_others(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.sale, PRODUCT, self.second.name)

		self.assertEqual(self.get_tags(tags=[self.summer])[self.sale], 1)

	def test_a_product_that_is_not_published_is_not_counted(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		frappe.db.set_value(PRODUCT, self.variant.name, "is_published", 0)
		self.refresh()

		self.assertNotIn(self.summer, self.get_tags() or {})

	def test_the_counts_follow_the_stock_filter(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.summer, PRODUCT, self.second.name)
		frappe.get_doc(
			{"doctype": "Bin", "item_code": self.second_size, "warehouse": self.warehouse, "actual_qty": 5}
		).insert(ignore_permissions=True)
		self.refresh()

		self.assertEqual(self.get_tags()[self.summer], 2)
		self.assertEqual(self.get_tags(in_stock=True)[self.summer], 1)

	def test_a_tag_filter_works_beside_the_category_tree(self):
		self.tag(self.summer, PRODUCT, self.variant.name)

		with keys_on("category_tree", "tag_facet"):
			total = catalog.list_products(tags=[self.summer])["total"]

		self.assertEqual(total, 1)

	def test_a_text_search_has_no_tags_facet(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		with keys_on("tag_facet"):
			facets = catalog.search("Colour", page_size=1)["facets"]

		self.assertNotIn("tags", facets)

	def test_a_text_search_narrowed_by_a_tag_keeps_the_pages_that_carry_it(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		with keys_on("tag_facet"):
			found = {card["id"] for card in catalog.search("Colour", tags=[self.summer])["products"]}

		self.assertEqual(found, {self.variant.name})

	def test_with_the_key_off_there_is_no_facet_and_the_filter_is_ignored(self):
		self.tag(self.summer, PRODUCT, self.variant.name)

		self.assertNotIn("tags", catalog.list_products()["facets"])
		page = catalog.list_products(tags=[self.summer], page_size=48)
		self.assertEqual({card["id"] for card in page["products"]}, {self.variant.name, self.second.name})

	def test_the_list_offers_at_most_fifty_tags(self):
		with keys_on("tag_facet"):
			from commera.webshop_catalog import tag_facet

			counts = {f"tag {number:03}": 1 for number in range(80)}
			self.assertEqual(len(tag_facet.shape(counts)), tag_facet.TAG_LIMIT)


class TestWebsiteItemTags(TagCase):
	"""Runs on the webshop's Website Item as a stand-in when the site has none."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)

	def test_a_tag_on_the_website_item_of_a_page_counts_for_the_page(self):
		website_item = frappe.get_doc(
			{
				"doctype": "Website Item",
				"item_code": self.second_template,
				"web_item_name": self.second_template,
			}
		).insert(ignore_permissions=True)
		self.tag(self.sale, "Website Item", website_item.name)

		self.assertEqual(self.get_tags()[self.sale], 1)
		self.assertEqual(self.get_listed(tags=[self.sale]), {self.second.name})


class TestShopPage(TagCase):
	def shop_page(self, **query):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path="/products", query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		self.refresh()
		return get_response_content(frappe.local.request.path)

	def test_the_list_offers_the_tags_and_a_chosen_tag_narrows_it(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		with keys_on("tag_facet"):
			page = self.shop_page()
			narrowed = self.shop_page(tags=self.summer)

		self.assertIn('data-filter="tags"', page)
		self.assertIn(f"<bdi>{self.summer}</bdi>", page)
		self.assertIn("2 products", page)
		self.assertIn("1 product", narrowed)
		self.assertIn(f'value="{self.summer}" checked', narrowed)

	def test_a_chosen_tag_is_a_chip_that_removes_it(self):
		self.tag(self.summer, PRODUCT, self.variant.name)
		with keys_on("tag_facet"):
			narrowed = self.shop_page(tags=self.summer)

		chip = re.search(rf'<a href="([^"]*)"[^>]*aria-label="Remove {self.summer}"', narrowed)
		self.assertIsNotNone(chip)
		self.assertNotIn("tags=", chip.group(1))

	def test_a_tag_with_quotes_and_an_ampersand_is_written_out_whole(self):
		name = f"Q\"uote & 'x {self.suffix}"
		self.tag(name, PRODUCT, self.variant.name)
		with keys_on("tag_facet"):
			page = self.shop_page()
			narrowed = self.shop_page(tags=name)

		escaped = f"Q&#34;uote &amp; &#39;x {self.suffix}"
		self.assertIn(f'value="{escaped}"', page)
		self.assertIn(f"<bdi>{escaped}</bdi>", page)
		self.assertNotIn('value="Q"uote', page)
		self.assertIn(f'value="{escaped}" checked', narrowed)
		self.assertIn("1 product", narrowed)

	def test_with_the_key_off_the_list_has_no_tags_pill(self):
		self.tag(self.summer, PRODUCT, self.variant.name)

		self.assertNotIn('data-filter="tags"', self.shop_page())
