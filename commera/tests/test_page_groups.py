# //// Neoffice — added file (no upstream equivalent): a product page is filed where its item is, today.
"""An item filed in another group in the ERP takes its pages with it: what reads the group of a page reads the item's."""

from contextlib import ExitStack
from unittest.mock import patch

import frappe

from commera import dormant
from commera import merchant_feed_rules as rules
from commera.api.admin import google_feed
from commera.catalog.recommendations import get_recommended_products
from commera.product_collections import add_store_collections_parent, remove_collection_products
from commera.sdk import catalog
from commera.search.record_builder import build_product_search_records
from commera.search.source_sync import PENDING_VARIANTS_FLAG
from commera.tests.test_promotion import PRODUCT, PromotionCase
from commera.webshop_catalog.fields import install_fields

SETTINGS = "Commera Settings"


class PageGroupCase(PromotionCase):
	def setUp(self):
		super().setUp()
		self.old = frappe.db.get_value(PRODUCT, self.second.name, "item_group")
		self.new = self.make_group("Seats", self.get_root_group(), 0)
		self.use_map([])

	def use_map(self, rows):
		settings = frappe.get_doc(SETTINGS)
		settings.set("ecommerce_item_group_mapping", [])
		for original, sold_as in rows:
			settings.append(
				"ecommerce_item_group_mapping",
				{"original_item_group": original, "ecommerce_item_group": sold_as},
			)
		settings.update_child_table("ecommerce_item_group_mapping")
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		self.addCleanup(frappe.clear_document_cache, SETTINGS, SETTINGS)

	def file_in(self, group, item=None):
		"""What the merchant does in the ERP: the item's form, saved."""
		doc = frappe.get_doc("Item", item or self.second_template)
		doc.item_group = group
		doc.save(ignore_permissions=True)

	def file_unseen(self, group):
		"""A change no hook of Commera sees: made while the shop slept, or before the page followed."""
		frappe.db.set_value("Item", self.second_template, "item_group", group)

	def group_of(self, page):
		return frappe.db.get_value(PRODUCT, page.name, "item_group")


class TestThePageFollowsItsItem(PageGroupCase):
	def test_a_new_page_takes_the_group_of_its_item_not_the_default_of_the_site(self):
		default = frappe.db.get_default("item_group")
		self.addCleanup(frappe.db.set_default, "item_group", default)
		frappe.db.set_default("item_group", self.old)
		template = self.make_item_template()
		frappe.db.set_value("Item", template, "item_group", self.new)

		page = self.make_style_attribute_variant({"S": self.make_size_item("S", template)}, template)

		self.assertEqual(self.group_of(page), self.new)

	def test_an_item_filed_elsewhere_takes_its_page_with_it(self):
		self.file_in(self.new)

		self.assertEqual(self.group_of(self.second), self.new)
		self.assertNotEqual(self.group_of(self.variant), self.new)

	def test_it_leaves_its_old_category_for_the_new_one_and_keeps_its_other_collections(self):
		other = self.make_group("By hand", self.get_root_group(), 0)
		self.choose([self.old, other])

		self.file_in(self.new)

		self.assertEqual(self.lists_showing_it(self.old, self.new, other), {self.new, other})
		self.assertEqual(self.rows(), [self.new, other])

	def test_the_collections_chosen_in_the_same_save_stand(self):
		self.choose([self.old])
		doc = frappe.get_doc("Item", self.second_template)
		doc.item_group = self.new
		doc.append("custom_collections", {"item_group": self.new})
		doc.save(ignore_permissions=True)

		self.assertEqual(self.rows(), [self.old, self.new])
		self.assertEqual(self.lists_showing_it(self.old, self.new), {self.old, self.new})

	def test_a_collection_taken_off_the_form_no_longer_lists_it(self):
		other = self.make_group("By hand", self.get_root_group(), 0)
		self.choose([self.old, other])

		self.choose([self.old])
		self.assertEqual(self.lists_showing_it(self.old, other), {self.old})

		self.choose([other])
		self.assertEqual(self.lists_showing_it(self.old, other), {self.old, other}, "its page names the first")

		self.choose([])
		self.assertEqual(self.lists_showing_it(self.old, other), {self.old})

	def test_a_row_replaced_with_the_group_in_one_save_leaves_the_old_category(self):
		other = self.make_group("By hand", self.get_root_group(), 0)
		self.choose([self.old])
		doc = frappe.get_doc("Item", self.second_template)
		doc.item_group = self.new
		doc.set("custom_collections", [{"item_group": other}])
		doc.save(ignore_permissions=True)

		self.assertEqual(self.rows(), [other])
		self.assertEqual(self.lists_showing_it(self.old, self.new, other), {other})

	def test_its_category_is_the_group_the_settings_sell_it_under(self):
		sold_as = self.make_group("Sold as", self.get_root_group(), 0)
		self.use_map([(self.new, sold_as)])
		self.choose([self.old])

		self.file_in(self.new)
		self.assertEqual(self.lists_showing_it(self.old, self.new, sold_as), {sold_as})
		self.assertEqual(self.group_of(self.second), sold_as)

		self.file_in(self.old)
		self.assertEqual(self.lists_showing_it(self.old, self.new, sold_as), {self.old})

	def test_an_item_filed_under_the_parent_of_the_categories_leaves_its_own_and_enters_none(self):
		self.choose([self.old])

		self.file_in(add_store_collections_parent())

		self.assertEqual(self.lists_showing_it(self.old), set())
		self.assertEqual(self.rows(), [])

	def choose(self, groups):
		doc = frappe.get_doc("Item", self.second_template)
		doc.set("custom_collections", [{"item_group": group} for group in groups])
		doc.save(ignore_permissions=True)

	def rows(self):
		return [row.item_group for row in frappe.get_doc("Item", self.second_template).custom_collections]

	def lists_showing_it(self, *groups):
		shown = frappe.get_all("Collection Product", {"product": self.second.configurator}, pluck="parent")
		return set(
			frappe.get_all(
				"Commera Collection", {"name": ["in", shown], "title": ["in", groups]}, pluck="title"
			)
		)

	def test_the_page_takes_the_group_the_settings_sell_it_under(self):
		sold_as = self.make_group("Sold as", self.get_root_group(), 0)
		self.use_map([(self.new, sold_as)])

		self.file_in(self.new)

		self.assertEqual(self.group_of(self.second), sold_as)

	def test_an_item_saved_without_a_change_of_group_leaves_its_page_alone(self):
		frappe.db.set_value(PRODUCT, self.second.name, "item_group", self.new)
		doc = frappe.get_doc("Item", self.second_template)
		doc.description = "Another text"
		doc.save(ignore_permissions=True)

		self.assertEqual(self.group_of(self.second), self.new)

	def test_the_products_like_it_follow(self):
		# The group answers for a product filed in no collection.
		for page in (self.variant, self.second):
			remove_collection_products(page.configurator)
		self.file_in(self.new)
		self.assertNotIn(self.second.name, self.like(self.variant))

		self.file_in(self.new, self.variant.item_style)

		self.assertIn(self.second.name, self.like(self.variant))

	def like(self, page):
		self.refresh()
		return [card["name"] for card in get_recommended_products(frappe.get_doc(PRODUCT, page.name))]

	def test_the_search_finds_it_by_its_new_group_and_no_longer_by_the_old_one(self):
		self.make_rule([self.second_size])
		frappe.local.flags.pop(PENDING_VARIANTS_FLAG, None)

		self.file_in(self.new)

		self.assertIn(self.second.name, frappe.local.flags.get(PENDING_VARIANTS_FLAG) or ())
		record = build_product_search_records([self.second.name])[0]
		self.assertEqual(record["item_group"], self.new)
		self.refresh()
		found = catalog.search("seats", page_size=48, on_sale=True)
		self.assertIn(self.second.name, {card["id"] for card in found["products"]})

	def test_the_settings_of_google_list_the_new_group(self):
		install_fields("google_feed")
		self.file_in(self.new)

		self.assertIn(self.new, [row["group"] for row in google_feed.get_google_categories()])
		frappe.db.set_value("Item Group", self.new, rules.CATEGORY, "436")
		self.assertEqual(rules.get_category(self.group_of(self.second)), "436")


class TestEveryPageIsPutRight(PageGroupCase):
	def test_the_patch_files_every_page_once(self):
		from commera.patches import file_the_pages_where_their_items_are as put_right

		self.file_unseen(self.new)
		with patch("commera.webshop_catalog.page_groups.enqueue_full_rebuild") as rebuild:
			put_right.execute()
			put_right.execute()

		self.assertEqual(self.group_of(self.second), self.new)
		rebuild.assert_called_once()

	def test_the_button_of_the_settings_follows_the_map_and_its_changes(self):
		sold_as = self.make_group("Sold as", self.get_root_group(), 0)
		self.file_in(self.new)
		self.use_map([(self.new, sold_as)])
		frappe.get_doc(SETTINGS).sync_item_group_mapping_to_ecommerce_items()
		self.assertEqual(self.group_of(self.second), sold_as)

		self.use_map([])
		frappe.get_doc(SETTINGS).sync_item_group_mapping_to_ecommerce_items()

		self.assertEqual(self.group_of(self.second), self.new, "a line taken out of the map")

	def test_a_shop_that_wakes_up_catches_up_with_what_changed_while_it_slept(self):
		self.file_unseen(self.new)

		self.wake_up()

		self.assertEqual(self.group_of(self.second), self.new)

	def wake_up(self):
		"""`activate` without its installation, which writes in the site's files and commits."""
		quiet = (
			"frappe.installer.update_site_config",
			"frappe.model.sync.sync_for",
			"frappe.utils.dashboard.sync_dashboards",
			"frappe.core.doctype.scheduled_job_type.scheduled_job_type.sync_jobs",
			"frappe.clear_cache",
			"frappe.db.commit",
		)
		with ExitStack() as patches:
			for name in quiet:
				patches.enter_context(patch(name))
			patches.enter_context(patch("frappe.get_hooks", return_value=frappe._dict()))
			patches.enter_context(patch("frappe.modules.patch_handler.get_patches_from_app", return_value=[]))
			dormant.activate()
