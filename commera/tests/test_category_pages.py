# //// Neoffice — added file (no upstream equivalent)
"""A page for a parent item group, and the category list with what a visitor finds in each category."""

from unittest.mock import patch

import frappe
from frappe.utils import CallbackManager
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import old_addresses
from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.storefront_cache import bump_epochs
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import category_pages

PRODUCT = "Style Attribute Variant"
DOMAINS = ("catalog", "shop", "prices", "stock")


class CategoryCase(IsolatedOnboarding):
	"""Two products, one in each of two categories ("Tents", "Chairs") that sit under a parent group ("Hire")
	which holds no product itself."""

	def setUp(self):
		super().setUp()
		self.enterContext(patch("commera.storefront_access.is_storefront_published", return_value=True))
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
		# //// Neoffice — the shop draws only the categories switched on (where the site has the switch).
		group.show_in_website = 1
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
		page = catalog.list_products(collection=handle, page_size=48)
		return {card["id"] for card in page["products"]}

	def test_a_parent_group_has_a_page_that_lists_its_whole_branch(self):
		handle = self.handle_of(self.parent)
		collection = catalog.get_collection(handle)

		self.assertEqual(collection["title"], self.parent)
		self.assertEqual(self.listed(handle), {self.tents_page, self.chairs_page})

	def test_a_leaf_category_lists_its_own_products_as_ever(self):
		self.assertEqual(self.listed(self.handle_of(self.tents)), {self.tents_page})

	def test_a_category_two_saves_gave_two_collections_lists_the_products_of_both(self):
		twin = self.make_collection(self.tents, self.chairs_page)
		frappe.db.set_value("Commera Collection", twin.name, "route_slug", self.handle_of(self.tents))
		self.refresh()

		self.assertEqual(self.listed(self.handle_of(self.tents)), {self.tents_page, self.chairs_page})
		self.assertEqual(self.get_facet(self.tents)["count"], 2)

	def test_a_selection_of_the_same_name_keeps_its_own_page(self):
		selection = self.make_collection(self.tents, self.chairs_page)
		self.refresh()

		self.assertNotEqual(selection.route_slug, self.handle_of(self.tents))
		self.assertEqual(self.listed(self.handle_of(self.tents)), {self.tents_page})

	def test_an_unknown_address_is_still_no_page(self):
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
		facets = catalog.search("Colour", page_size=1)["facets"]

		self.assertNotIn("categories", facets)


class TestTree(CategoryCase):
	def test_a_group_with_nothing_below_it_is_not_in_the_tree(self):
		self.make_group("Empty", self.parent)
		self.refresh()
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


class TestAddresses(CategoryCase):
	"""What neoffice_theme's Catégories screen links to where no category has a `route` of its own."""

	def test_a_category_a_visitor_finds_has_the_address_of_its_page(self):
		addresses = category_pages.get_category_addresses()

		self.assertEqual(addresses[self.tents], f"/products?category={self.handle_of(self.tents)}")
		self.assertEqual(addresses[self.parent], f"/products?category={self.handle_of(self.parent)}")

	def test_a_hidden_category_has_none(self):
		if not frappe.get_meta("Item Group").has_field("show_in_website"):
			self.skipTest("This site has no switch « on the shop »")
		frappe.db.set_value("Item Group", self.tents, "show_in_website", 0)
		self.refresh()

		self.assertNotIn(self.tents, category_pages.get_category_addresses())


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
		self.assertRegex(html, r"\b2 pro(duct|duit)s\b")  # in the language of the shop
		self.assertIn(f"category={self.handle_of(self.tents)}", html)

	def test_a_category_page_has_the_parent_in_its_trail(self):
		html = self.shop_page(category=self.handle_of(self.tents))

		self.assertIn(f"category={self.handle_of(self.parent)}", html)
		self.assertRegex(html, r"\b1 pro(duct|duit)\b")


class TestDeletedCategory(CategoryCase):
	"""A category deleted in the ERP takes its page away; what led there leads to the category above."""

	def setUp(self):
		super().setUp()
		self.old = f"shop/lamps-{frappe.scrub(self.suffix)}"
		keeper = frappe.new_doc("User")
		keeper.update({"email": f"keeper-{self.suffix}@example.com".lower(), "first_name": "Keeper"})
		keeper.send_welcome_email = 0
		keeper.append("roles", {"role": "Item Manager"})
		self.keeper = keeper.insert(ignore_permissions=True).name
		self.addCleanup(frappe.set_user, "Administrator")

	def make_empty_category(self, parent=None):
		group = self.make_group("Lamps", parent)
		collection = frappe.new_doc("Commera Collection")
		collection.update({"title": group, "enabled": 1})
		collection.insert(ignore_permissions=True)
		old_addresses.remember(self.old, f"/products?category={collection.route_slug}")
		return group, collection.name

	def delete_in_the_erp(self, group):
		"""As the person who keeps the articles does it: the right to delete a group, none on the shop's collections."""
		with self.set_user(self.keeper):
			frappe.delete_doc("Item Group", group)

	def test_its_empty_page_goes_and_its_old_address_leads_to_the_category_above(self):
		group, collection = self.make_empty_category(self.parent)

		self.delete_in_the_erp(group)

		self.assertFalse(frappe.db.exists("Commera Collection", collection))
		self.assertEqual(
			old_addresses.get_recorded(self.old), f"/products?category={self.handle_of(self.parent)}"
		)

	def test_without_a_category_above_its_old_address_leads_to_the_whole_list(self):
		group, _collection = self.make_empty_category()

		self.delete_in_the_erp(group)

		self.assertEqual(old_addresses.get_recorded(self.old), "/products")

	def test_a_page_that_still_lists_products_stays(self):
		group, collection = self.make_empty_category(self.parent)
		configurator = frappe.db.get_value(PRODUCT, self.tents_page, "configurator")
		doc = frappe.get_doc("Commera Collection", collection)
		doc.append("products", {"product": configurator})
		doc.save(ignore_permissions=True)
		target = old_addresses.get_recorded(self.old)

		self.delete_in_the_erp(group)

		self.assertTrue(frappe.db.exists("Commera Collection", collection))
		self.assertEqual(old_addresses.get_recorded(self.old), target)

	def test_a_page_a_menu_links_stays_and_the_category_is_deleted_all_the_same(self):
		group, collection = self.make_empty_category(self.parent)

		with patch.object(category_pages, "check_if_doc_is_linked", side_effect=frappe.LinkExistsError):
			self.delete_in_the_erp(group)

		self.assertFalse(frappe.db.exists("Item Group", group))
		self.assertTrue(frappe.db.exists("Commera Collection", collection))


class TestTheSitemapFollowsACategory(CategoryCase):
	def setUp(self):
		super().setUp()
		clear = patch("commera.webshop_catalog.migration.clear_sitemaps")
		self.clear = self.enterContext(clear)

	def check_it_is_read_again(self):
		"""Now, and once the change is committed: a page asked for in between keeps the former list."""
		self.clear.assert_called()
		self.clear.reset_mock()
		frappe.db.after_commit.run()
		self.clear.assert_called()
		self.clear.reset_mock()

	def test_a_category_switched_off_or_on_is_read_again(self):
		self.enterContext(patch.object(frappe.db, "after_commit", CallbackManager()))
		for shown in (0, 1):
			group = frappe.get_doc("Item Group", self.tents)
			group.show_in_website = shown
			group.save()

			self.check_it_is_read_again()

	def test_a_category_renamed_or_deleted_is_read_again(self):
		self.enterContext(patch.object(frappe.db, "after_commit", CallbackManager()))
		group = self.make_group("Lamps", self.parent)
		self.check_it_is_read_again()

		renamed = frappe.rename_doc("Item Group", group, f"{group} 2", force=True)
		self.check_it_is_read_again()

		frappe.delete_doc("Item Group", renamed, force=True)
		self.check_it_is_read_again()


class TestTheOldShopsSitemapFollowsACategory(CategoryCase):
	def test_a_category_switched_off_leaves_the_sitemap_at_once_and_comes_back(self):
		try:
			from webshop.webshop.seo import sitemaps
		except ImportError:
			self.skipTest("the old shop is not on this bench")
		self.addCleanup(sitemaps.clear_caches)
		route = f"tents-{self.suffix}"
		carrying = "webshop.webshop.product_data_engine.catalogue_scope.groups_carrying_items"
		groups = {"name": self.tents, "show_in_website": 1}
		self.enterContext(
			patch(carrying, side_effect=lambda: frappe.get_all("Item Group", groups, pluck="name"))
		)

		for shown in (1, 0, 1):
			group = frappe.get_doc("Item Group", self.tents)
			group.update({"show_in_website": shown, "route": route})
			group.save()

			listed = [link["route"] for link in sitemaps._category_links()]
			self.assertEqual(route in listed, bool(shown), listed)
