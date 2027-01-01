# //// Neoffice — added file (no upstream equivalent)
"""The site's menus (Builder's Site Menu) on a shop: a category switched off is not in them, an entry can show its
subcategories as the ERP arranges them, and the shop reads such a menu as it read its own."""

import unittest
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.website import utils as website_utils

from commera.commera.doctype.commera_menu.commera_menu import create_entry, create_menu, get_menu_tree
from commera.commera_b2b import terms
from commera.site_menu_links import search_categories
from commera.storefront import access as storefront_access
from commera.tests import test_shop_category_tree as category_case
from commera.tests.test_category_pages import CategoryCase
from commera.webshop_catalog import takeover
from commera.webshop_catalog.fields import install_fields

# //// Neoffice — the second CI lane runs the upstream Builder, which has no site menus: nothing here runs there
try:
	from builder.site_menu import tree
except ImportError:
	tree = None


def read(nodes):
	"""What a reader of the shop's menu gets of each entry, level by level."""
	return [(node["label"], node["href"], node["item_groups"], read(node["children"])) for node in nodes]


@unittest.skipUnless(tree, "the Builder installed here has no site menus")
class SiteMenuCase(CategoryCase):
	"""Two categories under a parent, Commera on, and a menu of the site."""

	switch_commera_on = category_case.TestShopCategoryTree.switch_commera_on
	forget_hooks = category_case.TestShopCategoryTree.forget_hooks

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		meta = frappe.get_meta("Item Group")
		cls.added_fields = [
			dict(field) for field in category_case.SHOP_FIELDS if not meta.has_field(field["fieldname"])
		]
		if cls.added_fields:
			create_custom_fields({"Item Group": [dict(field) for field in cls.added_fields]})
		install_fields()
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		for field in cls.added_fields:
			frappe.delete_doc("Custom Field", f"Item Group-{field['fieldname']}", force=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def setUp(self):
		super().setUp()
		self.switch_commera_on()
		self.menu = self.add(f"Shop categories {self.suffix}", None)

	def add(self, title, parent, **fields):
		entry = {"doctype": "Site Menu", "title": title, "parent_site_menu": parent, **fields}
		return frappe.get_doc(entry).insert(ignore_permissions=True).name

	def category(self, title, group, parent=None, **fields):
		return self.add(title, parent or self.menu, link_type="category", link_value=group, **fields)

	def switch(self, group, **values):
		frappe.db.set_value("Item Group", group, values)
		self.refresh()

	def shown(self):
		return [(node.label, [child.label for child in node.children]) for node in tree.tree(self.menu)]

	def drawn_before(self):
		"""A page the site keeps for its visitors."""
		# //// Neoffice — Frappe 16 keeps each drawn page under its own key, Frappe 15 in one hash
		if key := self.page_key():
			frappe.cache.set_value(key, "drawn before")
		else:
			frappe.cache.hset("website_page", f"essai-menu-{self.suffix}", "drawn before")

	def still_kept(self):
		if key := self.page_key():
			return frappe.cache.get_value(key)
		return frappe.cache.hget("website_page", f"essai-menu-{self.suffix}")

	def page_key(self):
		prefix = getattr(website_utils, "WEBSITE_PAGE_CACHE_PREFIX", None)
		return prefix and f"{prefix}essai-menu-{self.suffix}"


class TestSiteMenuOnTheShop(SiteMenuCase):
	def test_a_link_typed_to_the_terms_leaves_the_menu_while_the_shop_has_none(self):
		column = self.add("Help", self.menu, link_type="url", link_url="/help")
		for title, address in (
			("Terms", "/terms-and-conditions"),
			("Conditions", "/cgv"),
			("About", "/about"),
		):
			self.add(title, column, link_type="url", link_url=address)
		for answers, shown in ((True, ["Terms", "Conditions", "About"]), (False, ["About"])):
			with self.subTest(answers=answers), patch.object(terms, "has_terms_page", return_value=answers):
				self.assertEqual(self.shown(), [("Help", shown)])
				nodes = get_menu_tree(self.menu, enabled_only=True)
				self.assertEqual([child["label"] for child in nodes[0]["children"]], shown)

	def test_the_terms_of_the_former_shop_stay_in_the_menu_while_it_serves(self):
		"""It has a page of its own at the address, whatever this shop has: the link leaves only once this one is open."""
		column = self.add("Help", self.menu, link_type="url", link_url="/help")
		self.add("Terms", column, link_type="url", link_url="/terms-and-conditions")
		self.add("Conditions", column, link_type="url", link_url="/cgv")
		for former_serves, shown in ((True, ["Terms", "Conditions"]), (False, [])):
			with (
				self.subTest(former_serves=former_serves),
				patch.object(terms, "has_terms_page", return_value=False),
				patch.object(takeover, "is_serving", return_value=former_serves),
				patch.object(storefront_access, "is_storefront_published", return_value=not former_serves),
			):
				self.assertEqual(self.shown(), [("Help", shown)])

	def test_a_switched_off_category_is_not_in_the_menu(self):
		chairs = self.category("Chairs", self.chairs)
		self.add("Buying guide", chairs, link_type="url", link_url="/guide")
		self.category("Tents", self.tents)
		self.assertEqual(self.shown(), [("Chairs", ["Buying guide"]), ("Tents", [])])

		self.switch(self.chairs, show_in_website=0)

		self.assertEqual(self.shown(), [("Tents", [])])

	def test_the_collection_of_a_switched_off_category_is_not_in_the_menu(self):
		self.add("Chairs", self.menu, link_type="collection", link_value=self.chairs_collection)
		self.assertEqual(self.shown(), [("Chairs", [])])

		self.switch(self.chairs, show_in_website=0)

		self.assertEqual(self.shown(), [])

	def test_the_editor_offers_a_subcategory_under_the_name_of_its_parent(self):
		def offered(group):
			return {row["value"]: row["label"] for row in search_categories(group)}[group]

		self.assertEqual(offered(self.chairs), f"{self.parent} › {self.chairs}")  # noqa: RUF001
		# the root of all categories says nothing about the one under it
		self.assertEqual(offered(self.parent), self.parent)

	def test_an_entry_showing_its_subcategories_follows_the_erp(self):
		self.category("Hire", self.parent, with_branch=1)
		self.assertEqual(self.shown(), [("Hire", [self.chairs, self.tents])])

		self.switch(self.tents, weightage=10)
		self.assertEqual(self.shown(), [("Hire", [self.tents, self.chairs])])

		chairs = frappe.get_doc("Item Group", self.chairs)
		chairs.parent_item_group = self.get_root_group()
		chairs.save(ignore_permissions=True)
		self.refresh()
		self.assertEqual(self.shown(), [("Hire", [self.tents])])

		self.switch(self.tents, show_in_website=0)
		self.assertEqual(self.shown(), [("Hire", [])])

	def test_the_shop_reads_a_site_menu_as_it_read_its_own(self):
		own = create_menu(f"Own {self.suffix}", "Header").name
		hire = create_entry(own, "Hire", "Item Group", [self.parent]).name
		create_entry(hire, "Tents", "Item Group", [self.tents])
		create_entry(own, "Both", "Item Group", [self.tents, self.chairs])
		create_entry(own, "Chairs", "Item Group", [self.chairs])

		hire = self.category("Hire", self.parent)
		self.category("Tents", self.tents, hire)
		self.category("Both", f"{self.tents}|{self.chairs}")
		self.category("Chairs", self.chairs)

		for group_state in (1, 0):
			self.switch(self.chairs, show_in_website=group_state)
			self.assertEqual(
				read(get_menu_tree(self.menu, enabled_only=True)), read(get_menu_tree(own, enabled_only=True))
			)

	def test_a_category_changed_in_the_erp_draws_the_pages_again(self):
		self.category("Chairs", self.chairs)
		self.drawn_before()

		# //// Neoffice — another installed app may clear the site's cache on a category: ours is asked for
		with patch.object(
			website_utils, "clear_website_cache", wraps=website_utils.clear_website_cache
		) as drawn:
			group = frappe.get_doc("Item Group", self.chairs)
			group.custom_displayname = f"Seats {self.suffix}"
			group.save(ignore_permissions=True)

		drawn.assert_called()
		self.assertIsNone(self.still_kept())

	def test_a_category_removed_in_the_erp_draws_the_pages_again(self):
		stools = self.make_group("Stools", self.parent)
		self.category("Chairs", self.chairs)
		self.drawn_before()

		with patch.object(
			website_utils, "clear_website_cache", wraps=website_utils.clear_website_cache
		) as drawn:
			frappe.delete_doc("Item Group", stools, ignore_permissions=True)

		drawn.assert_called()
		self.assertIsNone(self.still_kept())

	def test_a_category_renamed_in_the_erp_keeps_its_entry(self):
		# //// Neoffice — the entry holds the category's name as text, where the shop's own menu held a link
		stools = self.make_group("Stools", self.parent)
		both = self.category("Both", f"{self.tents}|{stools}")

		frappe.rename_doc("Item Group", stools, f"Benches {self.suffix}", force=True)

		self.assertEqual(
			frappe.db.get_value("Site Menu", both, "link_value"), f"{self.tents}|Benches {self.suffix}"
		)

	def test_a_collection_changed_draws_the_pages_again(self):
		self.add("Chairs", self.menu, link_type="collection", link_value=self.chairs_collection)
		self.drawn_before()

		collection = frappe.get_doc("Commera Collection", self.chairs_collection)
		collection.enabled = 0
		collection.save(ignore_permissions=True)

		self.assertIsNone(self.still_kept())
