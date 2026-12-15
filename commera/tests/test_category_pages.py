# //// Neoffice — added file (no upstream equivalent)
"""A page for a parent item group, and the category list with what a visitor finds in each category,
behind `commera_category_tree`."""

from unittest.mock import patch

import frappe
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.storefront_cache import bump_epochs
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.webshop_catalog import category_pages

PRODUCT = "Style Attribute Variant"
DOMAINS = ("catalog", "shop", "prices", "stock")


class CategoryCase(IsolatedOnboarding):
	"""Two products, one in each of two categories ("Tents", "Chairs") that sit under a parent group ("Hire")
	which holds no product itself."""

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.parent = self.make_group("Hire", is_group=1)
		self.tents = self.make_group("Tents", self.parent)
		self.chairs = self.make_group("Chairs", self.parent)
		self.tents_page = self.make_publishable(self.variant, self.size_item_codes)
		second_template = self.make_item_template()
		second_size = self.make_size_item("S", second_template)
		self.chairs_page = self.make_publishable(
			self.make_style_attribute_variant({"S": second_size}, second_template), [second_size]
		)
		self.make_collection(self.tents, self.tents_page)
		self.chairs_collection = self.make_collection(self.chairs, self.chairs_page).name
		self.refresh()
		self.addCleanup(self.refresh)

	def refresh(self):
		bump_epochs(*DOMAINS, immediate=True)

	def make_group(self, label, parent=None, is_group=0):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"{label} {self.suffix}"
		group.parent_item_group = parent or self.get_root_group()
		group.is_group = is_group
		group.custom_displayname = group.item_group_name
		return group.insert().name

	def make_publishable(self, variant, item_codes):
		for item_code in item_codes:
			self.set_price(item_code, 10)
		frappe.db.set_value(PRODUCT, variant.name, "is_published", 1)
		return variant.name

	def make_collection(self, title, product_page):
		configurator = frappe.db.get_value(PRODUCT, product_page, "configurator")
		collection = frappe.new_doc("Commera Collection")
		collection.title = title
		collection.enabled = 1
		collection.append("products", {"product": configurator})
		return collection.insert(ignore_permissions=True)

	def handle_of(self, group):
		return frappe.scrub(group)

	def stock(self, product_page):
		item_code = frappe.get_doc(PRODUCT, product_page).sizes[0].item_code
		frappe.get_doc(
			{"doctype": "Bin", "item_code": item_code, "warehouse": self.warehouse, "actual_qty": 5}
		).insert(ignore_permissions=True)
		self.refresh()

	def get_facet(self, group, **arguments):
		"""The node of `group` in the category facet of a list read, or None."""
		with keys_on("category_tree", "stock_filter"):
			facets = catalog.list_products(page_size=1, **arguments)["facets"]
		return find(facets.get("categories", []), self.handle_of(group))


def find(nodes, handle):
	for node in nodes:
		if node["value"] == handle:
			return node
		if found := find(node["children"], handle):
			return found
	return None


class TestParentPage(CategoryCase):
	def listed(self, handle):
		with keys_on("category_tree"):
			page = catalog.list_products(collection=handle, page_size=48)
		return {card["id"] for card in page["products"]}

	def test_a_parent_group_has_a_page_that_lists_its_whole_branch(self):
		handle = self.handle_of(self.parent)
		with keys_on("category_tree"):
			collection = catalog.get_collection(handle)

		self.assertEqual(collection["title"], self.parent)
		self.assertEqual(self.listed(handle), {self.tents_page, self.chairs_page})

	def test_a_leaf_category_lists_its_own_products_as_ever(self):
		self.assertEqual(self.listed(self.handle_of(self.tents)), {self.tents_page})

	def test_with_the_key_off_a_parent_group_has_no_page(self):
		self.assertIsNone(catalog.get_collection(self.handle_of(self.parent)))
		with self.assertRaises(frappe.DoesNotExistError):
			catalog.list_products(collection=self.handle_of(self.parent))

	def test_an_unknown_address_is_still_no_page(self):
		with keys_on("category_tree"):
			self.assertIsNone(catalog.get_collection("no-such-category"))
			self.assertIsNone(catalog.get_collection(""))


class TestCategoryCounts(CategoryCase):
	def test_every_category_counts_what_a_visitor_finds_in_it(self):
		parent = self.get_facet(self.parent)

		self.assertEqual(parent["count"], 2)
		self.assertEqual(
			{child["label"]: child["count"] for child in parent["children"]}, {self.chairs: 1, self.tents: 1}
		)

	def test_the_count_of_a_category_is_the_total_of_its_page(self):
		for group in (self.parent, self.tents, self.chairs):
			with keys_on("category_tree"):
				total = catalog.list_products(collection=self.handle_of(group))["total"]
			self.assertEqual(self.get_facet(group)["count"], total, group)

	def test_a_product_that_is_not_published_is_not_counted(self):
		frappe.db.set_value(PRODUCT, self.tents_page, "is_published", 0)
		self.refresh()

		self.assertIsNone(self.get_facet(self.tents))
		self.assertEqual(self.get_facet(self.parent)["count"], 1)

	def test_the_counts_follow_the_stock_filter(self):
		self.stock(self.chairs_page)

		self.assertEqual(self.get_facet(self.parent)["count"], 2)
		in_stock = self.get_facet(self.parent, in_stock=True)
		self.assertEqual(in_stock["count"], 1)
		self.assertEqual([child["label"] for child in in_stock["children"]], [self.chairs])

	def test_a_product_in_two_categories_counts_once_in_their_parent(self):
		configurator = frappe.db.get_value(PRODUCT, self.tents_page, "configurator")
		chairs = frappe.get_doc("Commera Collection", self.chairs_collection)
		chairs.append("products", {"product": configurator})
		chairs.save(ignore_permissions=True)
		self.refresh()

		self.assertEqual(self.get_facet(self.chairs)["count"], 2)
		self.assertEqual(self.get_facet(self.parent)["count"], 2)

	def test_a_text_search_has_no_category_facet(self):
		with keys_on("category_tree"):
			facets = catalog.search("Colour", page_size=1)["facets"]

		self.assertNotIn("categories", facets)

	def test_with_the_key_off_the_answer_is_the_one_it_was(self):
		self.assertNotIn("categories", catalog.list_products(page_size=1)["facets"])


class TestTree(CategoryCase):
	def test_a_group_with_nothing_below_it_is_not_in_the_tree(self):
		self.make_group("Empty", self.parent)
		self.refresh()
		with keys_on("category_tree"):
			labels = [node["label"] for node in category_pages.get_tree()]

		self.assertNotIn(f"Empty {self.suffix}", labels)

	def test_the_trail_and_the_children_of_a_category(self):
		tree = self.get_facet(self.parent)
		trail, children = category_pages.get_trail_and_children([tree], self.handle_of(self.tents))

		self.assertEqual([node["label"] for node in trail], [self.parent])
		self.assertEqual(children, [])
		self.assertEqual(
			[
				node["label"]
				for node in category_pages.get_trail_and_children([tree], self.handle_of(self.parent))[1]
			],
			[self.chairs, self.tents],
		)


class TestShopPage(CategoryCase):
	def shop_page(self, **query):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path="/products", query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		with patch.dict(frappe.local.conf, {"commera_category_tree": 1}):
			self.refresh()
			return get_response_content(frappe.local.request.path)

	def test_the_list_offers_the_category_tree_with_counts(self):
		html = self.shop_page()

		self.assertIn('data-filter="category"', html)
		self.assertIn(f"category={self.handle_of(self.tents)}", html)
		self.assertIn(f"<bdi>{self.tents}</bdi>", html)

	def test_a_parent_page_names_itself_and_links_the_categories_below(self):
		html = self.shop_page(category=self.handle_of(self.parent))

		self.assertIn(f"<bdi>{self.parent}</bdi>", html)
		self.assertIn("2 products", html)
		self.assertIn(f"category={self.handle_of(self.tents)}", html)

	def test_a_category_page_has_the_parent_in_its_trail(self):
		html = self.shop_page(category=self.handle_of(self.tents))

		self.assertIn(f"category={self.handle_of(self.parent)}", html)
		self.assertIn("1 product", html)

	def test_with_the_key_off_the_list_has_no_category_pill(self):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path="/products").get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict()

		self.assertNotIn('data-filter="category"', get_response_content(frappe.local.request.path))
