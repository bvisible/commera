# //// Neoffice — added file (no upstream equivalent)
"""The shop draws the category tree of the ERP (neoffice_theme's Catégories screen): a category switched off is not on
it, its order is the shop's weight, and a category Commera makes is on it."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import set_request

from commera import dormant
from commera.api.admin import catalog as admin_catalog
from commera.category_tree import add_item_group
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	create_entry,
	create_menu,
	get_menu_tree,
)
from commera.commera_ecommerce.doctype.commera_menu.menu_links import add_link_targets
from commera.product_collections import add_store_collections_parent
from commera.sdk import catalog
from commera.tests.test_category_pages import CategoryCase
from commera.webshop_catalog import category_pages, listing
from commera.webshop_catalog.fields import install_fields

# The webshop brings these to Item Group: a site without it has neither.
SHOP_FIELDS = (
	{"fieldname": "show_in_website", "fieldtype": "Check", "label": "Show In Website"},
	{"fieldname": "weightage", "fieldtype": "Int", "label": "Weightage"},
)


class SwitchCase(CategoryCase):
	"""The categories of CategoryCase, on a site whose categories have the switch « On the shop »."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		meta = frappe.get_meta("Item Group")
		cls.added_fields = [dict(field) for field in SHOP_FIELDS if not meta.has_field(field["fieldname"])]
		if cls.added_fields:
			create_custom_fields({"Item Group": [dict(field) for field in cls.added_fields]})
		install_fields()
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		# Left in place, the switch would be off on every category the tests after this one create.
		for field in cls.added_fields:
			frappe.delete_doc("Custom Field", f"Item Group-{field['fieldname']}", force=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def switch(self, group, **values):
		frappe.db.set_value("Item Group", group, values)
		self.refresh()


class TestShopCategoryTree(SwitchCase):
	def nodes(self):
		return {node["group"]: node for node in category_pages.sorted_nodes(category_pages.get_tree())}

	def handle_of_collection(self, name):
		return frappe.db.get_value("Commera Collection", name, "route_slug")

	def collection_of(self, group):
		return frappe.db.get_value("Commera Collection", {"title": group}, "name")

	def test_a_category_switched_off_leaves_the_shop(self):
		self.assertIn(self.chairs, self.nodes())

		self.switch(self.chairs, show_in_website=0)

		self.assertNotIn(self.chairs, self.nodes())
		self.assertIn(self.tents, self.nodes())
		self.assertIsNone(self.get_facet(self.chairs))
		self.assertIsNotNone(self.get_facet(self.tents))

	def test_what_sits_under_a_switched_off_category_leaves_with_it(self):
		self.switch(self.parent, show_in_website=0)

		nodes = self.nodes()
		for group in (self.parent, self.tents, self.chairs):
			self.assertNotIn(group, nodes)

	def test_the_heaviest_category_comes_first(self):
		self.switch(self.chairs, weightage=10)
		self.switch(self.tents, weightage=20)

		children = [child["group"] for child in self.nodes()[self.parent]["children"]]

		self.assertEqual(children, [self.tents, self.chairs])

	def test_a_switched_off_category_has_no_page(self):
		handle = self.handle_of_collection(self.chairs_collection)
		self.assertIsNotNone(catalog.get_collection(handle))

		self.switch(self.chairs, show_in_website=0)

		self.assertIsNone(catalog.get_collection(handle))
		self.assertNotIn(handle, [row["handle"] for row in catalog.list_collections(menu_only=False)])

	def test_a_collection_chosen_as_one_is_not_a_category(self):
		"""A selection the merchant lists under « Collections » stays, though it wears a category's name."""
		frappe.db.set_value("Commera Collection", self.chairs_collection, listing.GROUP_FIELD, "Collection")

		self.switch(self.chairs, show_in_website=0)

		self.assertIsNotNone(catalog.get_collection(self.handle_of_collection(self.chairs_collection)))
		self.assertEqual(self.nodes()[self.chairs]["collection"], self.chairs_collection)

	def test_the_holder_commera_files_categories_in_is_not_one(self):
		holder = add_store_collections_parent()
		self.switch(holder, show_in_website=0)
		lanterns = self.make_group("Lanterns", holder)
		self.make_collection(lanterns, self.tents_page)
		self.refresh()

		self.assertIn(lanterns, self.nodes())
		self.assertNotIn(holder, self.nodes())

	def test_the_categories_page_keeps_the_tree(self):
		for name in (self.collection_of(self.tents), self.chairs_collection):
			frappe.db.set_value("Commera Collection", name, listing.GROUP_FIELD, "Category")
		self.switch(self.chairs, weightage=10)
		self.switch(self.tents, weightage=20)
		tents = self.handle_of_collection(self.collection_of(self.tents))
		chairs = self.handle_of_collection(self.chairs_collection)

		self.assertEqual(self.tiles_of(tents, chairs), [tents, chairs])

		self.switch(self.chairs, show_in_website=0)

		self.assertEqual(self.tiles_of(tents, chairs), [tents])

	def tiles_of(self, *handles):
		"""The addresses of the « Categories » tiles among `handles`, in the order the page draws them."""
		groups = listing.get_categories_page()["groups"]
		urls = [tile["url"] for group in groups if group["key"] == "Category" for tile in group["tiles"]]
		return [handle for url in urls for handle in handles if url.endswith(f"category={handle}")]

	def test_a_menu_entry_to_a_switched_off_category_is_dead(self):
		entry = frappe._dict(link_type="Collection", link_collection=self.chairs_collection)
		add_link_targets([entry])
		self.assertTrue(entry.link_resolved)

		self.switch(self.chairs, show_in_website=0)
		add_link_targets([entry])

		self.assertFalse(entry.link_resolved)

	def test_a_switched_off_category_leaves_the_shop_menu(self):
		"""The entries a menu is seeded with link the category itself, not its collection."""
		menu = create_menu(f"Menu {self.suffix}", "Header").name
		create_entry(menu, "Tents", "Item Group", [self.tents])
		create_entry(menu, "Chairs", "Item Group", [self.chairs])
		create_entry(menu, "Both", "Item Group", [self.tents, self.chairs])
		self.assertEqual({node["label"] for node in self.menu_of(menu)}, {"Tents", "Chairs", "Both"})

		self.switch(self.chairs, show_in_website=0)

		shop = {node["label"]: node for node in self.menu_of(menu)}
		self.assertEqual(set(shop), {"Tents", "Both"})
		self.assertEqual(shop["Both"]["item_groups"], [self.tents])
		self.assertIn("Chairs", {node["label"] for node in get_menu_tree(menu)})

	def menu_of(self, menu):
		return get_menu_tree(menu, enabled_only=True)

	def test_a_category_made_in_commera_is_on_the_shop(self):
		self.switch_commera_on()
		self.ask_as_the_dashboard("commera.api.admin.catalog.create_category")
		made = admin_catalog.create_category(f"Lamps {self.suffix}")["name"]
		filed = add_item_group(f"Ropes {self.suffix}", self.get_root_group(), "", False)

		for group in (made, filed):
			self.assertEqual(frappe.db.get_value("Item Group", group, "show_in_website"), 1, group)

	def test_a_category_made_outside_commera_keeps_its_switch(self):
		self.switch_commera_on()
		self.ask_as_the_dashboard("frappe.client.insert")
		made = frappe.new_doc("Item Group")
		made.item_group_name = f"Nails {self.suffix}"
		made.parent_item_group = self.get_root_group()
		made.insert()

		self.assertEqual(frappe.db.get_value("Item Group", made.name, "show_in_website"), 0)

	def switch_commera_on(self):
		"""Commera's hooks, on a site that has not switched it on (dormant.py)."""
		before = frappe.local.conf.get(dormant.ACTIVE_KEY)
		frappe.local.conf[dormant.ACTIVE_KEY] = 1
		self.forget_hooks()
		self.addCleanup(self.forget_hooks)
		self.addCleanup(frappe.local.conf.__setitem__, dormant.ACTIVE_KEY, before)

	def forget_hooks(self):
		getattr(frappe.local, "request_cache", {}).clear()
		if hasattr(frappe.local, "doc_events_hooks"):
			del frappe.local.doc_events_hooks

	def ask_as_the_dashboard(self, method):
		previous = getattr(frappe.local, "request", None)
		self.addCleanup(setattr, frappe.local, "request", previous)
		set_request(method="POST", path=f"/api/v2/method/{method}")
