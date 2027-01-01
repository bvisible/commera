# //// Neoffice — added file (no upstream equivalent)
"""What the shop says of a product is read on its Website Item, a size without one follows its model; and a collection
goes on being its item group's when the group is renamed (webshop_catalog/shop_sheet.py, category_groups.py)."""

import frappe

from commera.catalog.collection_products import get_product_collections, sync_mirrored_categories
from commera.tests.shop_sheet_support import use_sheets
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import category_groups, shop_sheet

SHEET, TICK = shop_sheet.WEBSITE_ITEM, shop_sheet.BACKORDER


class TestASizeFollowsItsModel(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		self.first, self.second = self.size_item_codes
		self.items = [self.item_template, self.first, self.second]

	def get_both(self) -> tuple[set, set]:
		"""The same question, item by item and in one query."""
		found = shop_sheet.get_ticked_query(TICK).run(pluck=True)
		return shop_sheet.get_ticked(self.items, TICK), set(found) & set(self.items)

	def test_without_a_sheet_a_size_says_what_its_model_says(self):
		shop_sheet.write_product(self.item_template, {}, for_all={TICK: 1})
		frappe.db.delete(SHEET, {"item_code": ("in", [self.first, self.second])})

		self.assertEqual(self.get_both(), (set(self.items), set(self.items)))

	def test_its_own_sheet_has_the_last_word(self):
		shop_sheet.write_product(self.item_template, {}, for_all={TICK: 1})
		shop_sheet.ensure_sheet(self.first)
		frappe.db.set_value(SHEET, {"item_code": self.first}, TICK, 0)

		kept = {self.item_template, self.second}
		self.assertEqual(self.get_both(), (kept, kept))

	def test_nothing_said_is_a_no(self):
		self.assertEqual(self.get_both(), (set(), set()))


class TestARenamedGroupKeepsItsProducts(IsolatedOnboarding):
	def make_group(self, label: str) -> str:
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"{label} {self.suffix}"
		group.parent_item_group = self.get_root_group()
		return group.insert().name

	def test_the_products_added_by_hand_stay_in_it(self):
		group, new = self.make_group("Garden"), f"Outdoor {self.suffix}"
		product = frappe.db.get_value("Style Attribute Configurator", {"item_template": self.item_template})
		sync_mirrored_categories(product, [group])
		self.assertIn(group, get_product_collections([self.item_template])[self.item_template])

		frappe.rename_doc("Item Group", group, new)

		self.assertIn(new, get_product_collections([self.item_template])[self.item_template])

	def test_a_name_another_collection_bears_is_left_to_it(self):
		group, other = self.make_group("Garden"), self.make_group("Terrace")
		product = frappe.db.get_value("Style Attribute Configurator", {"item_template": self.item_template})
		sync_mirrored_categories(product, [group, other])

		category_groups.follow_the_rename(None, None, group, other)

		self.assertTrue(frappe.db.exists(category_groups.COLLECTION, {"title": group}))
