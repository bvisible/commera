# //// Neoffice — added file (no upstream equivalent)
"""The second-hand products of the shop: a "Second-hand" filter of the list, and the /occasions page,
behind `commera_occasions`. A unit is second-hand when its Item says Second-hand or Refurbished."""

import re
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.shop_themes import theme_resolver
from commera.storefront_cache import bump_epochs
from commera.tests.test_webshop_condition import WEBSHOP_FIELD
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.webshop_catalog import listing, preflight

PRODUCT = "Style Attribute Variant"
DOMAINS = ("catalog", "shop", "prices", "stock")


class OccasionCase(IsolatedOnboarding):
	"""Two published products: `self.variant` is new, `self.second` holds one unit marked by the tests."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.get_meta("Item").has_field("item_condition"):
			create_custom_fields({"Item": [WEBSHOP_FIELD]})
		frappe.db.commit()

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
		self.refresh()
		self.addCleanup(self.refresh)

	def refresh(self):
		bump_epochs(*DOMAINS, immediate=True)

	def mark(self, condition, item_code=None):
		frappe.db.set_value("Item", item_code or self.second_size, "item_condition", condition)
		self.refresh()

	def get_used_count(self, **arguments):
		"""The count of the second-hand facet of a list read, `None` when the read has no such facet."""
		with keys_on("occasions", "stock_filter"):
			facets = catalog.list_products(page_size=1, **arguments)["facets"]
		return {facet["value"]: facet["count"] for facet in facets.get("condition", [])}.get("used")

	def get_listed(self, **arguments):
		with keys_on("occasions", "stock_filter"):
			page = catalog.list_products(page_size=48, **arguments)
		return {card["id"] for card in page["products"]}


class TestSecondHandFilter(OccasionCase):
	def test_the_filter_keeps_the_pages_that_hold_a_second_hand_unit(self):
		self.mark("Second-hand")

		self.assertEqual(self.get_listed(condition="used"), {self.second.name})

	def test_a_refurbished_unit_is_second_hand_too(self):
		self.mark("Refurbished")

		self.assertEqual(self.get_listed(condition="used"), {self.second.name})

	def test_a_new_unit_is_not(self):
		self.assertEqual(self.get_listed(condition="used"), set())

	def test_the_item_of_a_page_without_sizes_counts_as_well(self):
		frappe.db.set_value("Item", self.second_template, "item_condition", "Second-hand")
		self.refresh()

		self.assertEqual(self.get_listed(condition="used"), {self.second.name})

	def test_the_facet_counts_the_second_hand_pages_that_a_visitor_finds(self):
		self.mark("Second-hand")

		self.assertEqual(self.get_used_count(), 1)

	def test_there_is_no_facet_while_no_page_is_second_hand(self):
		self.assertIsNone(self.get_used_count())

	def test_the_count_follows_the_other_filters(self):
		self.mark("Second-hand")
		frappe.get_doc(
			{
				"doctype": "Bin",
				"item_code": self.size_item_codes[0],
				"warehouse": self.warehouse,
				"actual_qty": 5,
			}
		).insert(ignore_permissions=True)
		self.refresh()

		self.assertEqual(self.get_used_count(), 1)
		self.assertIsNone(self.get_used_count(in_stock=True))

	def test_a_page_that_is_not_published_is_not_counted(self):
		self.mark("Second-hand")
		frappe.db.set_value(PRODUCT, self.second.name, "is_published", 0)
		self.refresh()

		self.assertIsNone(self.get_used_count())

	def test_with_the_key_off_there_is_no_facet_and_the_filter_is_ignored(self):
		self.mark("Second-hand")
		with keys_on("stock_filter"):
			page = catalog.list_products(condition="used", page_size=48)

		self.assertNotIn("condition", page["facets"])
		self.assertEqual({card["id"] for card in page["products"]}, {self.variant.name, self.second.name})

	def test_a_text_search_can_be_narrowed_and_offers_no_facet(self):
		self.mark("Second-hand")
		with keys_on("occasions"):
			found = catalog.search("Colour", condition="used")

		self.assertEqual({card["id"] for card in found["products"]}, {self.second.name})
		self.assertNotIn("condition", found["facets"])


class TestSecondHandMigration(OccasionCase):
	def not_new(self, condition):
		group = {"website_rows": [frappe._dict(item_code="X", item_condition=condition)]}
		items = {"X": frappe._dict(item_condition=condition)}
		return preflight.get_not_new(group, items, ["X"])

	def test_a_second_hand_item_stays_blocked_while_the_key_is_off(self):
		self.assertEqual(self.not_new("Second-hand"), ["X"])
		self.assertEqual(self.not_new("Refurbished"), ["X"])

	def test_with_the_key_on_a_second_hand_item_can_become_a_page(self):
		with keys_on("occasions"):
			self.assertEqual(self.not_new("Second-hand"), [])
			self.assertEqual(self.not_new("Refurbished"), [])
			self.assertEqual(self.not_new("New"), [])

	def test_a_condition_the_shop_does_not_know_stays_blocked(self):
		with keys_on("occasions"):
			self.assertEqual(self.not_new("Damaged"), ["X"])


class TestOccasionsPage(OccasionCase):
	def find_page(self):
		theme_dir = frappe.get_app_path("commera", "themes", "commera_standard")
		context = {"theme_name": "Commera Standard", "dirs": [theme_dir]}
		routes = {"routes": [], "dynamic_pages_enabled": True}
		with patch.object(theme_resolver, "get_render_theme_context", return_value=context):
			with patch.object(theme_resolver, "get_compiled_routes", return_value=routes):
				return theme_resolver.find_theme_page("occasions")

	def shop_page(self, path="/products", **query):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path=path, query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		self.refresh()
		return get_response_content(frappe.local.request.path)

	def test_with_the_key_off_the_theme_leaves_the_address_to_the_merchant(self):
		self.assertIsNone(self.find_page())

		with keys_on("occasions"):
			self.assertEqual(self.find_page()[1], listing.OCCASIONS_TEMPLATE)

	def test_the_page_lists_the_second_hand_products_only(self):
		self.mark("Second-hand")
		with keys_on("occasions"):
			html = self.shop_page("/occasions")

		self.assertIn("<h1", html)
		self.assertIn("Second-hand", html)
		self.assertIn("1 product", html)
		self.assertIn(self.second.display_name, html)
		self.assertNotIn(self.variant.display_name, html)

	def test_the_list_offers_the_filter_with_its_count_and_a_chip_to_drop_it(self):
		self.mark("Second-hand")
		with keys_on("occasions"):
			page = self.shop_page()
			narrowed = self.shop_page(condition="used")

		self.assertIn('name="condition" value="used"', page)
		self.assertIn("2 products", page)
		self.assertIn('name="condition" value="used" checked', narrowed)
		self.assertIn("1 product", narrowed)
		chip = re.search(r'<a href="([^"]*)"[^>]*aria-label="Remove Second-hand"', narrowed)
		self.assertIsNotNone(chip)
		self.assertNotIn("condition=", chip.group(1))

	def test_with_the_key_off_the_list_has_no_second_hand_filter(self):
		self.mark("Second-hand")

		self.assertNotIn('name="condition"', self.shop_page())

	def test_a_shop_with_no_second_hand_product_has_an_empty_page(self):
		with keys_on("occasions"):
			html = self.shop_page("/occasions")

		self.assertIn("0 products", html)
