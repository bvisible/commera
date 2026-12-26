# //// Neoffice — added file (no upstream equivalent)

# The shop follows the Website Item: a product is made, published and withdrawn as its Website Item is
# published, changed or taken off. Commera's own pages are a working copy.

import re
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import frappe

from commera import merged_products, old_addresses, webshop_migration  # //// Neoffice
from commera.catalog.publish import get_unpublishable_options
from commera.commera_ecommerce.doctype.bulk_publish_variants.bulk_publish_variants import (
	set_variants_published,
)
from commera.option_filters import get_option_facets
from commera.patches import fill_the_options_of_the_shops_pages
from commera.sdk import catalog

# //// Neoffice — our M1-M5 test lives in test_webshop_catalog_migration.py (upstream owns test_webshop_migration.py).
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import category_pages, follow, migration, put_online, website_items

FOLLOW_JOB = "commera.webshop_catalog.follow.follow_website_item"


@contextmanager
def what_the_commit_queues():
	"""`frappe.enqueue`, called for the follow once the save is committed: nothing is before."""
	with patch.object(frappe, "enqueue") as enqueue, patch.object(frappe.db, "after_commit") as after:
		yield enqueue
		assert FOLLOW_JOB not in [call.args[0] for call in enqueue.call_args_list if call.args]
		for said in after.add.call_args_list:
			if getattr(said.args[0], "func", None) is follow.queue_follow:
				said.args[0]()


class FollowCase(MigrationCase):
	def sync(self, product):
		return follow.sync_product(product)

	def get_live_sizes(self, product):
		return sorted(
			{
				code
				for page in self.get_pages(product)
				if page.is_published
				for code in self.get_sizes(page.name)
			}
		)

	def take_off(self, item_code):
		frappe.db.set_value("Website Item", {"item_code": item_code}, "published", 0)


class TestThePublicationFollowsTheWebsiteItem(FollowCase):
	def test_a_published_simple_item_gets_a_live_page(self):
		self.publish(self.plain)

		self.sync(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])

	def test_a_published_template_gets_live_pages_with_its_published_sizes(self):
		self.publish(self.template, *self.variants)

		self.sync(self.template)

		pages = self.get_pages(self.template)
		self.assertTrue(pages)
		self.assertTrue(all(page.is_published for page in pages))
		self.assertEqual(self.get_live_sizes(self.template), sorted(self.variants))

	def test_a_variant_taken_off_is_no_longer_sold_but_the_template_stays(self):
		self.publish(self.template, *self.variants)
		self.sync(self.template)

		self.take_off(self.variants[1])
		self.sync(self.template)

		self.assertEqual(self.get_live_sizes(self.template), [self.variants[0]])

	def test_a_used_unit_marked_sold_keeps_its_page(self):
		if not frappe.get_meta("Website Item").has_field("sold"):
			self.skipTest("this webshop keeps no used units")
		self.publish(self.plain)
		self.sync(self.plain)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "sold", 1)

		self.sync(self.plain)
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])

		self.take_off(self.plain)
		self.sync(self.plain)
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

	def test_a_variant_published_later_is_sold_on_the_same_pages(self):
		self.publish(self.template, self.variants[0])
		self.sync(self.template)
		self.assertEqual(self.get_live_sizes(self.template), [self.variants[0]])

		self.publish(self.variants[1])
		self.sync(self.template)

		self.assertEqual(self.get_live_sizes(self.template), sorted(self.variants))

	def test_a_variant_published_later_is_added_once(self):
		self.publish(self.template, self.variants[0])
		self.sync(self.template)
		self.publish(self.variants[1])
		self.sync(self.template)

		self.sync(self.template)

		sizes = [code for page in self.get_pages(self.template) for code in self.get_sizes(page.name)]
		self.assertEqual(sorted(sizes), sorted(self.variants))

	def make_coloured_template(self, options=(("A", "A"), ("A", "B"))):
		"""A template of two axes, colour and size, with the sizes A and B of the colour A unless told otherwise."""
		from erpnext.controllers.item_variant import create_variant

		colour, size = self.make_attribute("Hue"), self.make_attribute("Width")
		item = frappe.new_doc("Item")
		item.item_code = f"FOL-TPL-{frappe.generate_hash(length=8).upper()}"
		item.item_name = item.item_code
		item.item_group = self.item_group
		item.stock_uom = "Nos"
		item.has_variants = 1
		item.variant_based_on = "Item Attribute"
		for attribute in (colour, size):
			item.append("attributes", {"attribute": attribute})
		item.insert()
		variants = []
		for hue, value in options:
			variant = create_variant(item.name, {colour: hue, size: value})
			variant.insert()
			self.make_price(variant.name, 10)
			variants.append(variant.name)
		return item.name, variants

	def test_a_size_published_later_joins_the_page_of_its_colour(self):
		template, (first, second) = self.make_coloured_template()
		self.publish(template, first)
		self.sync(template)
		pages = self.get_pages(template)

		self.publish(second)
		self.sync(template)

		self.assertEqual([page.name for page in self.get_pages(template)], [page.name for page in pages])
		self.assertEqual(self.get_live_sizes(template), sorted([first, second]))

	def test_the_undo_takes_a_later_size_away_again(self):
		template, (first, second) = self.make_coloured_template()
		self.publish(template, first)
		self.sync(template)
		self.publish(second)
		self.sync(template)
		self.assertTrue(
			frappe.db.exists(
				"Color Size Item", {"item_code": second, "parenttype": "Style Attribute Variant"}
			)
		)

		migration.rollback(["pages"])

		self.assertFalse(
			frappe.db.exists(
				"Color Size Item", {"item_code": second, "parenttype": "Style Attribute Variant"}
			)
		)
		self.assertTrue(
			frappe.db.exists("Color Size Item", {"item_code": first, "parenttype": "Style Attribute Variant"})
		)

	def get_option_rows(self, template):
		return sorted(
			frappe.get_all(
				"Variant Option Value",
				filters={"parent": ["in", [page.name for page in self.get_pages(template)]]},
				fields=["item_code", "attribute", "value", "position"],
				as_list=True,
			)
		)

	def get_size_filter(self, attribute):
		"""What the list offers under this attribute: {value: number of pages}."""
		for facet in get_option_facets({}):
			if facet["name"] == attribute:
				return {value["value"]: value["count"] for value in facet["values"]}
		return {}

	def test_a_size_published_later_is_in_the_filters_and_leaves_them_with_its_sale(self):
		template, (first, second) = self.make_coloured_template()
		width = frappe.get_doc("Item", template).attributes[1].attribute
		self.publish(template, first)
		self.sync(template)
		self.assertEqual(self.get_size_filter(width), {"A": 1})

		self.publish(second)
		self.sync(template)
		self.assertEqual(
			self.get_option_rows(template), sorted([(first, width, "A", 2), (second, width, "B", 2)])
		)
		self.assertEqual(self.get_size_filter(width), {"A": 1, "B": 1})

		self.take_off(second)
		self.sync(template)
		self.assertEqual(self.get_size_filter(width), {"A": 1})

	def test_the_undo_takes_the_options_of_a_later_size_away_again(self):
		template, (first, second) = self.make_coloured_template()
		self.publish(template, first)
		self.sync(template)
		before = self.get_option_rows(template)
		self.publish(second)
		self.sync(template)

		migration.rollback(["pages"])

		self.assertEqual(self.get_option_rows(template), before)

	def test_the_patch_gives_a_page_carried_before_the_options_its_sizes_back(self):
		template, variants = self.make_coloured_template()
		width = frappe.get_doc("Item", template).attributes[1].attribute
		self.publish(template, *variants)
		self.publish(self.plain)
		self.sync(template)
		self.sync(self.plain)
		as_imported = {product: self.get_option_rows(product) for product in (template, self.plain)}
		pages = [page.name for product in as_imported for page in self.get_pages(product)]
		frappe.db.delete("Variant Option Value", {"parent": ["in", pages]})
		self.assertEqual(self.get_size_filter(width), {})

		fill_the_options_of_the_shops_pages.execute()
		fill_the_options_of_the_shops_pages.execute()

		self.assertEqual({product: self.get_option_rows(product) for product in as_imported}, as_imported)
		self.assertEqual(self.get_size_filter(width), {"A": 1, "B": 1})

	def save_ticked(self, item_code, published):
		"""As the merchant does it, on the form: the hooks of the save run."""
		website_item = frappe.get_doc("Website Item", {"item_code": item_code})
		website_item.published = published
		website_item.save()

	def test_the_page_of_a_colour_taken_off_goes_offline_and_comes_back_as_the_merchant_left_it(self):
		template, codes = self.make_coloured_template((("A", "A"), ("B", "A"), ("B", "B")))
		first, second, third = codes
		self.publish(template, *codes)
		self.sync(template)
		page = self.get_page_of(second)
		self.assertNotEqual(page, self.get_page_of(first))
		frappe.db.set_value(migration.PAGE, page, "meta_title", "ZZ written by the merchant")

		for code in (second, third):
			self.save_ticked(code, 0)
		self.sync(template)
		self.sync(template)
		said = frappe.db.get_value(migration.PAGE, page, ["is_published", "meta_title"])
		self.assertEqual(said, (0, "ZZ written by the merchant"))
		self.assertEqual(self.get_live_sizes(template), [first])

		# The whole product off and on again leaves that colour off.
		self.save_ticked(template, 0)
		self.save_ticked(template, 1)
		self.save_ticked(first, 1)
		self.sync(template)
		self.assertEqual(self.get_live_sizes(template), [first])

		# Nothing to complete on it, for the merchant's Home.
		self.assertNotIn(page, [row["variant"] for row in get_unpublishable_options(limit=0)])

		# One size of the two comes back: alone, on the same page.
		self.save_ticked(second, 1)
		self.sync(template)
		self.assertEqual(self.get_page_of(second), page)
		self.assertEqual(self.get_live_sizes(template), sorted([first, second]))
		self.assertFalse(frappe.db.get_value("Website Item", {"item_code": third}, "published"))
		self.assertEqual(
			frappe.db.get_value(migration.PAGE, page, "meta_title"), "ZZ written by the merchant"
		)

	def test_a_size_taken_off_while_the_page_is_rebuilt_is_not_put_back_on_sale(self):
		"""Two sizes unticked one after the other: the job of the first put the page, and the second one, online again."""
		template, (first, second, third) = self.make_coloured_template((("A", "A"), ("B", "A"), ("B", "B")))
		self.publish(template, first, second, third)
		self.sync(template)
		page = self.get_page_of(second)
		self.save_ticked(second, 0)
		rebuild = migration.RUNNERS["products"]

		def rebuild_then_untick(*args):
			report = rebuild(*args)
			self.save_ticked(third, 0)
			return report

		with patch.dict(migration.RUNNERS, {"products": rebuild_then_untick}):
			self.sync(template)

		self.assertFalse(frappe.db.get_value("Website Item", {"item_code": third}, "published"))
		self.assertFalse(frappe.db.get_value(migration.PAGE, page, "is_published"))
		self.assertEqual(self.get_live_sizes(template), [first])

	def test_one_size_of_two_taken_off_while_its_page_comes_back_stays_off(self):
		template, (first, second, third) = self.make_coloured_template((("A", "A"), ("B", "A"), ("B", "B")))
		self.publish(template, first, second, third)
		self.sync(template)
		page = self.get_page_of(second)
		for code in (second, third):
			self.save_ticked(code, 0)
		self.sync(template)
		for code in (second, third):
			self.save_ticked(code, 1)
		rebuild = migration.RUNNERS["products"]

		def rebuild_then_untick(*args):
			report = rebuild(*args)
			self.save_ticked(third, 0)
			return report

		with patch.dict(migration.RUNNERS, {"products": rebuild_then_untick}):
			self.sync(template)

		self.assertTrue(frappe.db.get_value(migration.PAGE, page, "is_published"))
		self.assertFalse(frappe.db.get_value("Website Item", {"item_code": third}, "published"))
		self.assertEqual(self.get_live_sizes(template), sorted([first, second]))

	def test_a_whole_run_fills_again_the_page_of_a_colour_put_back_on_sale(self):
		template, (first, second) = self.make_coloured_template((("A", "A"), ("B", "B")))
		self.publish(template, first, second)
		self.sync(template)
		page = self.get_page_of(second)
		self.save_ticked(second, 0)
		self.sync(template)
		self.assertEqual(self.get_live_sizes(template), [first])

		# Written without a save, so only a run of the whole shop sees it.
		frappe.db.set_value("Website Item", {"item_code": second}, "published", 1)
		migration.run_steps(["products", "publication"], [template])
		self.assertEqual(self.get_page_of(second), page)
		self.assertEqual(self.get_live_sizes(template), sorted([first, second]))

		# Those sizes taken back alone: the page has nothing to sell, it is not left online.
		journal = migration.get_journal()
		migration.undo_pages(journal)
		self.assertFalse(frappe.db.get_value(migration.PAGE, page, "is_published"))

	def get_page_of(self, item_code):
		return frappe.db.get_value(
			"Color Size Item", {"item_code": item_code, "parenttype": migration.PAGE}, "parent"
		)

	def test_a_variant_taken_off_and_put_back_is_sold_again(self):
		self.publish(self.template, *self.variants)
		self.sync(self.template)
		self.take_off(self.variants[1])
		self.sync(self.template)

		frappe.db.set_value("Website Item", {"item_code": self.variants[1]}, "published", 1)
		self.sync(self.template)

		self.assertEqual(self.get_live_sizes(self.template), sorted(self.variants))

	def test_a_product_taken_off_is_withdrawn_and_its_page_is_kept(self):
		self.publish(self.plain)
		self.sync(self.plain)
		page = self.get_pages(self.plain)[0].name

		self.take_off(self.plain)
		self.sync(self.plain)

		self.assertEqual([(row.name, row.is_published) for row in self.get_pages(self.plain)], [(page, 0)])

	def test_published_again_it_comes_back_on_the_same_page(self):
		self.publish(self.plain)
		self.sync(self.plain)
		page = self.get_pages(self.plain)[0].name
		self.take_off(self.plain)
		self.sync(self.plain)

		frappe.db.set_value("Website Item", {"item_code": self.plain}, "published", 1)
		self.sync(self.plain)

		self.assertEqual([(row.name, row.is_published) for row in self.get_pages(self.plain)], [(page, 1)])

	def test_a_product_taken_off_stays_off_when_another_one_is_saved(self):
		self.publish(self.plain, self.template, *self.variants)
		self.sync(self.plain)
		self.sync(self.template)
		self.take_off(self.plain)
		self.sync(self.plain)

		self.sync(self.template)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])
		self.assertFalse(frappe.db.get_value("Website Item", {"item_code": self.plain}, "published"))

	def test_a_product_blocked_for_a_while_comes_back_with_a_run_of_the_whole_shop(self):
		self.publish(self.plain)
		self.sync(self.plain)
		frappe.db.set_value("Item", self.plain, "is_sales_item", 0)
		self.sync(self.plain)
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])
		frappe.db.set_value("Item", self.plain, "is_sales_item", 1)

		self.run_migration("products", "publication")

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])

	def test_a_page_the_merchant_took_off_stays_off_when_the_whole_shop_runs_again(self):
		self.publish(self.plain)
		self.run_migration("products", "publication")
		page = self.get_pages(self.plain)[0]
		self.assertTrue(page.is_published)
		frappe.db.set_value(migration.PAGE, page.name, "is_published", 0)

		self.run_migration("products", "publication")

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

	def test_a_deleted_website_item_withdraws_its_product(self):
		website_item = self.make_website_item(self.plain, published=1)
		self.sync(self.plain)

		frappe.delete_doc("Website Item", website_item.name, force=True)
		self.own_website_items.remove(website_item.name)
		self.sync(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

	def delete_website_item(self, item_code):
		"""As the merchant deletes it, the queue stopped: no job follows."""
		name = frappe.db.get_value("Website Item", {"item_code": item_code})
		with what_the_commit_queues():
			frappe.delete_doc("Website Item", name, force=True)
		if name in self.own_website_items:
			self.own_website_items.remove(name)

	def test_a_deleted_website_item_is_off_sale_before_any_job_runs(self):
		self.publish(self.plain)
		self.sync(self.plain)
		[page] = self.get_pages(self.plain)
		self.assertTrue(page.is_published)

		self.delete_website_item(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

	def test_a_product_deleted_from_the_erp_shop_takes_all_its_colours_off_at_once(self):
		self.publish(self.template, *self.variants)
		self.sync(self.template)

		self.delete_website_item(self.template)
		self.assertEqual(self.get_live_sizes(self.template), [])

		self.sync(self.template)
		self.assertEqual(self.get_live_sizes(self.template), [], "the job agrees")

	def test_a_size_whose_website_item_is_deleted_is_off_sale_at_once_and_the_others_stay(self):
		template, (first, second) = self.make_coloured_template()
		self.publish(template, first, second)
		self.sync(template)

		self.delete_website_item(second)
		self.assertEqual(self.get_live_sizes(template), [first])

		self.sync(template)
		self.assertEqual(self.get_live_sizes(template), [first], "the job agrees")

	def test_a_website_item_made_again_puts_the_product_back_online(self):
		self.publish(self.plain)
		self.sync(self.plain)
		self.delete_website_item(self.plain)

		self.publish(self.plain)
		self.sync(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])

	def test_a_size_unticked_then_deleted_stays_off_sale(self):
		template, (first, second) = self.make_coloured_template()
		self.publish(template, first, second)
		self.sync(template)
		self.take_off(second)
		self.assertEqual(website_items.get_variants_off_sale([first, second]), {second})

		self.delete_website_item(second)

		self.assertEqual(self.get_live_sizes(template), [first])

	def test_a_size_deleted_leaves_a_page_made_in_the_store_too(self):
		template, (first, second) = self.make_coloured_template()
		put_online.put_item_online(template)
		created = migration.get_journal().get("products", {}).get("created", {}).get(migration.PAGE, [])
		self.assertFalse(set(created) & {page.name for page in self.get_pages(template)})
		self.assertEqual(self.get_live_sizes(template), sorted([first, second]))

		self.delete_website_item(second)
		self.assertEqual(self.get_live_sizes(template), [first])

		self.publish(second)
		self.sync(template)
		self.assertEqual(self.get_live_sizes(template), sorted([first, second]), "made again, it is back")

	def test_the_last_size_deleted_takes_a_page_made_in_the_store_offline_and_leaves_it_whole(self):
		template, (first, second) = self.make_coloured_template()
		put_online.put_item_online(template)

		self.delete_website_item(second)
		self.delete_website_item(first)

		[page] = self.get_pages(template)
		self.assertFalse(page.is_published)
		self.assertEqual(self.get_sizes(page.name), [first])

	def test_a_size_deleted_from_a_draft_made_in_the_store_is_put_online_again(self):
		template, (first, second) = self.make_coloured_template()
		put_online.add_product(template)
		website_items.ensure_website_items(template)

		self.delete_website_item(second)
		put_online.put_item_online(second)

		self.assertIn(second, self.get_live_sizes(template))

	def test_the_old_shops_items_deleted_with_its_app_leave_the_addresses(self):
		self.publish(self.plain)
		self.sync(self.plain)
		[page] = self.get_pages(self.plain)
		target = old_addresses.page_address(page.route)
		old_addresses.remember("zz-old/plain", target)

		website_item = frappe.db.get_value("Website Item", {"item_code": self.plain})
		# //// Neoffice — the follow asks whether the Website Item can be loaded, not for the webshop's name (R14, step 1).
		with patch("commera.doctype_owner.is_doctype_loadable", return_value=False):
			frappe.delete_doc("Website Item", website_item, force=True)
			self.sync(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])
		self.assertEqual(old_addresses.get_recorded("zz-old/plain"), target)

	def test_a_product_that_can_no_longer_be_sold_is_withdrawn(self):
		self.publish(self.plain)
		self.sync(self.plain)

		frappe.db.set_value("Item", self.plain, "disabled", 1)
		self.sync(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

	def test_only_the_named_product_is_touched(self):
		self.publish(self.plain, self.template, *self.variants)

		self.sync(self.plain)

		self.assertEqual(len(self.get_pages(self.plain)), 1)
		self.assertEqual(self.get_pages(self.template), [])

	def test_running_again_makes_nothing_more(self):
		self.publish(self.plain)
		self.sync(self.plain)
		pages = self.count("Style Attribute Variant")
		configurators = self.count("Style Attribute Configurator")

		self.sync(self.plain)

		self.assertEqual(self.count("Style Attribute Variant"), pages)
		self.assertEqual(self.count("Style Attribute Configurator"), configurators)

	def test_the_items_prices_and_stock_do_not_move(self):
		self.publish(self.plain)
		before = frappe.db.get_all(
			"Item Price", filters={"item_code": self.plain}, fields=["name", "price_list_rate"]
		)

		self.sync(self.plain)

		after = frappe.db.get_all(
			"Item Price", filters={"item_code": self.plain}, fields=["name", "price_list_rate"]
		)
		self.assertEqual(before, after)


class TestTheWebsiteItemQueuesItsProduct(FollowCase):
	def queued(self, **website_item):
		with what_the_commit_queues() as enqueue:
			self.make_website_item(**website_item)
		return enqueue

	def test_saving_a_website_item_queues_its_product(self):
		enqueue = self.queued(item_code=self.plain, published=1)

		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args[0], FOLLOW_JOB)
		self.assertEqual(enqueue.call_args.kwargs["product"], self.plain)

	def test_a_save_asks_for_one_job_and_that_job_brings_the_search_up_to_date(self):
		"""A spreadsheet of a thousand lines queued a second job for each of them, for the search alone."""
		website_item = self.make_website_item(self.plain, published=1)
		self.sync(self.plain)
		pages = [page.name for page in self.get_pages(self.plain)]

		with (
			what_the_commit_queues() as enqueue,
			patch("commera.search.sync.enqueue_upsert_many") as upsert,
			patch("commera.storefront_cache.bump_epochs") as forgotten,
		):
			follow.on_website_item_change(website_item)
		upsert.assert_not_called()
		self.assertEqual([queued.args[0] for queued in enqueue.call_args_list], [FOLLOW_JOB])
		self.assertIn(("catalog",), [said.args for said in forgotten.call_args_list])

		with patch("commera.search.sync.enqueue_upsert_many") as upsert:
			follow.follow_website_item(self.plain)
		self.assertTrue(pages)
		self.assertIn(set(pages), [set(call.args[1]) for call in upsert.call_args_list])

	def test_the_website_item_of_a_variant_queues_its_template(self):
		enqueue = self.queued(item_code=self.variants[0], published=1)

		self.assertEqual(enqueue.call_args.kwargs["product"], self.template)

	def test_a_stock_manager_who_publishes_it_gives_the_product_its_page(self):
		self.publish(self.plain)
		manager = f"zz-r2-{frappe.generate_hash(length=8)}@example.com"
		user = frappe.get_doc(
			{"doctype": "User", "email": manager, "first_name": "ZZ", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		user.add_roles("Item Manager", "Stock Manager")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(manager)

		follow.follow_website_item(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])
		self.assertEqual(frappe.session.user, manager)

	def test_a_job_the_base_stopped_is_asked_again(self):
		"""Two writes at the same instant: the base stops one, and the page never took what the ERP had saved."""
		self.publish(self.plain)
		user = frappe.session.user
		for stopped in (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
			with (
				self.subTest(stopped=stopped.__name__),
				patch.object(follow.migration, "save_journal", side_effect=stopped),
				self.assertRaises(frappe.RetryBackgroundJobError),
			):
				frappe.db.savepoint("before_the_job")
				follow.follow_website_item(self.plain)
			self.assertEqual(frappe.session.user, user)
			# What Frappe does before it runs the job again.
			frappe.db.rollback(save_point="before_the_job")

		follow.follow_website_item(self.plain)
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])

	def test_the_job_waits_for_the_save_to_be_committed(self):
		"""Asked before, a job that ends between the question and the commit left the save to nobody."""
		with patch.object(frappe, "enqueue") as enqueue, patch.object(frappe.db, "after_commit") as after:
			self.make_website_item(item_code=self.plain, published=1)
			self.assertEqual(enqueue.call_args_list, [])
			follows = [said.args[0] for said in after.add.call_args_list]
			follows = [said for said in follows if getattr(said, "func", None) is follow.queue_follow]
			marked = []
			enqueue.side_effect = lambda *args, **kwargs: marked.append(
				frappe.cache.hexists(follow.CHANGED_AGAIN, self.plain)
			)
			follows[0]()
		self.assertEqual(marked, [True], "marked first, a job still running sees it")

	def test_a_save_made_while_the_job_runs_is_followed_too(self):
		website_item = self.make_website_item(self.plain, published=1)
		runs = []

		def save_during_the_first(product):
			runs.append(product)
			if runs.count(product) == 1:
				with what_the_commit_queues():
					follow.on_website_item_change(website_item)
			return {}

		with (
			patch.object(follow, "sync_product", side_effect=save_during_the_first),
			patch.object(frappe.db, "commit", side_effect=lambda: runs.append("a fresh reading")),
		):
			follow.follow_website_item(self.plain)
			self.assertEqual(runs, ["a fresh reading", self.plain] * 2)
			follow.follow_website_item(self.plain)
		self.assertEqual(runs.count(self.plain), 3, "nothing saved since: once is enough")

	def test_deleting_a_website_item_queues_its_product(self):
		website_item = self.make_website_item(self.plain, published=1)

		with what_the_commit_queues() as enqueue:
			frappe.delete_doc("Website Item", website_item.name, force=True)

		self.own_website_items.remove(website_item.name)
		ours = [call for call in enqueue.call_args_list if call.args[0] == FOLLOW_JOB]
		self.assertEqual([call.kwargs["product"] for call in ours], [self.plain])


class TestTheContentFollowsTheWebsiteItem(FollowCase):
	def setUp(self):
		super().setUp()
		self.publish(self.plain, web_item_name="Oak Table", seo_title="Oak Table | Shop")
		self.change(website_image="/files/old.jpg")
		self.sync(self.plain)
		self.page = self.get_pages(self.plain)[0].name

	def change(self, **values):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, values)

	def get_images(self):
		return frappe.get_all(
			"Website Slideshow Item",
			filters={"parent": self.page, "parenttype": "Style Attribute Variant"},
			order_by="idx",
			fields=["image", "idx"],
		)

	def test_a_new_name_and_a_new_title_follow(self):
		self.change(web_item_name="Walnut Table", seo_title="Walnut Table | Shop")

		self.sync(self.plain)

		page = frappe.get_doc("Style Attribute Variant", self.page)
		self.assertEqual((page.display_name, page.meta_title), ("Walnut Table", "Walnut Table | Shop"))

	def test_a_replaced_picture_replaces_the_old_one_with_no_gap_in_the_order(self):
		self.change(website_image="/files/new.jpg")

		self.sync(self.plain)

		self.assertEqual([(row.image, row.idx) for row in self.get_images()], [("/files/new.jpg", 1)])

	def test_a_picture_dropped_from_the_slideshow_goes_and_the_others_stay_in_order(self):
		slideshow = frappe.get_doc(
			{
				"doctype": "Website Slideshow",
				"slideshow_name": f"Follow {self.suffix}",
				"slideshow_items": [{"image": "/files/one.jpg"}, {"image": "/files/two.jpg"}],
			}
		).insert()
		self.change(slideshow=slideshow.name)
		self.sync(self.plain)
		self.assertEqual(
			[row.image for row in self.get_images()], ["/files/old.jpg", "/files/one.jpg", "/files/two.jpg"]
		)

		slideshow.reload()
		slideshow.slideshow_items = [
			row for row in slideshow.slideshow_items if row.image != "/files/one.jpg"
		]
		slideshow.save()
		self.sync(self.plain)

		self.assertEqual(
			[(row.image, row.idx) for row in self.get_images()],
			[("/files/old.jpg", 1), ("/files/two.jpg", 2)],
		)

	def test_a_website_item_with_no_picture_leaves_the_pictures_of_the_page(self):
		self.change(website_image=None)

		self.sync(self.plain)

		self.assertEqual([row.image for row in self.get_images()], ["/files/old.jpg"])


class TestTheRichContentFollowsTheWebsiteItem(FollowCase):
	def setUp(self):
		super().setUp()
		self.publish(self.plain, short_description="Solid oak", web_long_description="<p>Made to last</p>")
		self.edit(
			tabs=[{"label": "Care", "content": "<p>Wash</p>"}, {"label": "Size", "content": "<p>Wide</p>"}]
		)
		self.sync(self.plain)

	def edit(self, **values):
		website_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		for fieldname, value in values.items():
			if isinstance(value, list):
				website_item.set(fieldname, [])
				for row in value:
					website_item.append(fieldname, row)
			else:
				website_item.set(fieldname, value)
		website_item.save()
		self.sync(self.plain)

	def get_page(self):
		return catalog.get_product(self.get_pages(self.plain)[0].route)

	def get_tabs(self):
		return [(tab["title"], tab["content"]) for tab in self.get_page()["content"].get("tabs", [])]

	def test_a_new_description_is_the_one_of_the_page(self):
		self.edit(web_long_description="<p>Built to last</p>")

		self.assertIn("Built to last", self.get_page()["description_html"])

	def test_an_edited_tab_is_the_one_of_the_page(self):
		self.edit(
			tabs=[{"label": "Care", "content": "<p>Rinse</p>"}, {"label": "Size", "content": "<p>Wide</p>"}]
		)

		self.assertEqual(self.get_tabs(), [("Care", "<p>Rinse</p>"), ("Size", "<p>Wide</p>")])

	def test_a_film_uploaded_in_the_old_catalogue_plays_on_the_page(self):
		film = frappe.get_doc(doctype="File", file_name="unboxing.mp4", content=b"a film").insert()
		self.addCleanup(Path(film.get_full_path()).unlink, missing_ok=True)

		self.edit(
			videos=[
				{"source": "Hosted file", "file": film.file_url, "title": "Unboxing"},
				{"source": "YouTube", "url": "https://youtu.be/a1", "title": "On the web"},
			]
		)

		page = self.get_page()
		self.assertEqual(
			[(video["title"], video["url"], video["is_file"]) for video in page["content"]["videos"]],
			[("Unboxing", film.file_url, True), ("On the web", "https://youtu.be/a1", False)],
		)

	def test_a_tab_taken_off_the_website_item_goes(self):
		self.edit(tabs=[{"label": "Size", "content": "<p>Wide</p>"}])

		self.assertEqual(self.get_tabs(), [("Size", "<p>Wide</p>")])

	def test_all_the_tabs_taken_off_leave_none(self):
		self.edit(tabs=[])

		self.assertEqual(self.get_tabs(), [])

	def test_nothing_of_it_is_written_on_the_item(self):
		before = frappe.db.get_value("Item", self.plain, "*", as_dict=True)

		self.edit(short_description="Oiled oak", web_long_description="<p>Built to last</p>", on_backorder=1)

		self.assertEqual(frappe.db.get_value("Item", self.plain, "*", as_dict=True), before)


class TestTheAddressStaysTheWebsiteItems(FollowCase):
	"""Google, the sitemap and the product feed already hold the address the Website Item has."""

	ROUTE = "products/oak-table-x7k2q"

	def setUp(self):
		super().setUp()
		self.publish(self.plain, route=self.ROUTE)

	def get_route(self, product=None):
		return frappe.db.get_value("Style Attribute Variant", {"item_style": product or self.plain}, "route")

	def test_a_page_keeps_the_address_of_its_website_item_over_its_name(self):
		self.sync(self.plain)

		self.assertEqual(self.get_route(), "oak-table-x7k2q")

	def test_a_new_address_on_the_website_item_follows(self):
		self.sync(self.plain)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "route", "products/oak-table-new")

		self.sync(self.plain)

		self.assertEqual(self.get_route(), "oak-table-new")

	def test_an_address_another_page_holds_is_not_taken(self):
		other = self.make_priced_plain_item()
		self.publish(other, route=self.ROUTE)
		self.sync(other)

		self.sync(self.plain)

		self.assertEqual(self.get_route(other), "oak-table-x7k2q")
		self.assertNotEqual(self.get_route(), "oak-table-x7k2q")
		self.assertTrue(
			frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "is_published")
		)

	def test_a_website_item_without_an_address_leaves_the_page_one(self):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "route", None)

		self.sync(self.plain)

		self.assertTrue(self.get_route())

	def test_the_same_address_is_not_redirected_to_itself(self):
		self.sync(self.plain)

		self.run_migration("redirects")

		self.assertIsNone(old_addresses.get_recorded(self.ROUTE))

	def test_the_product_feed_leads_to_commera_whether_the_webshop_one_was_on_or_not(self):
		self.run_migration("redirects")

		self.assertEqual(old_addresses.get_recorded("feeds/google.xml"), "/feeds/google-merchant.xml")


class TestTheWebsiteItemTakesTheAddressOfItsPage(FollowCase):
	"""The sitemap, the product feed and IndexNow read the Website Item's address: it is where Commera answers."""

	NESTED = "products/chairs/oak-table-x7k2q"

	def setUp(self):
		super().setUp()
		# //// Neoffice — upstream's importer gives a page the address its Website Item had, when it fits (140
		# //// characters); the page here is the one that takes another address, so the limit is set under this one's.
		patcher = patch.object(webshop_migration, "MAX_ROUTE_LENGTH", 20)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.publish(self.plain, route=self.NESTED)

	def get_website_route(self):
		return frappe.db.get_value("Website Item", {"item_code": self.plain}, "route")

	def get_page_route(self):
		return frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "route")

	def test_a_nested_address_becomes_the_one_of_the_page(self):
		self.sync(self.plain)

		self.assertEqual(self.get_website_route(), f"products/{self.get_page_route()}")

	def test_the_old_address_leads_to_the_new_one(self):
		self.sync(self.plain)

		self.assertEqual(old_addresses.get_recorded(self.NESTED), f"/products/{self.get_page_route()}")

	def test_a_second_sync_changes_nothing(self):
		self.sync(self.plain)
		route = self.get_website_route()
		modified = frappe.db.get_value("Website Item", {"item_code": self.plain}, "modified")

		self.sync(self.plain)

		self.assertEqual(self.get_website_route(), route)
		self.assertEqual(frappe.db.get_value("Website Item", {"item_code": self.plain}, "modified"), modified)

	def test_an_address_another_website_item_holds_is_not_taken(self):
		self.sync(self.plain)
		page_route = self.get_page_route()
		other = self.make_priced_plain_item()
		self.publish(other, route="products/chairs/other-x7k2q")
		frappe.db.set_value("Website Item", {"item_code": other}, "route", f"products/{page_route}")
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "route", self.NESTED)

		self.sync(self.plain)

		self.assertEqual(self.get_website_route(), self.NESTED)

	def test_the_undo_gives_the_website_item_its_address_back(self):
		self.run_migration("products", "pages", "publication")
		self.assertNotEqual(self.get_website_route(), self.NESTED)

		migration.rollback(["pages"])

		self.assertEqual(self.get_website_route(), self.NESTED)


class TestEachColourKeepsItsAddress(FollowCase):
	"""Colours put on sale one by one: none takes the address of another, and an address given does not move."""

	def setUp(self):
		super().setUp()
		self.suffix = frappe.generate_hash(length=6)
		self.names = [f"{word}{self.suffix}" for word in ("Red", "Grey", "Black")]
		self.model, self.colours = self.make_model()

	def make_model(self):
		from erpnext.controllers.item_variant import create_variant

		attribute = frappe.get_doc(
			{
				"doctype": "Item Attribute",
				"attribute_name": f"Hue {self.suffix}",
				"item_attribute_values": [{"attribute_value": name, "abbr": name} for name in self.names],
			}
		).insert()
		item = frappe.new_doc("Item")
		item.update({"item_code": f"LAMP-{self.suffix}", "item_group": self.item_group, "stock_uom": "Nos"})
		item.update({"has_variants": 1, "variant_based_on": "Item Attribute"})
		item.append("attributes", {"attribute": attribute.name})
		item.insert()
		colours = []
		for name in self.names:
			variant = create_variant(item.name, {attribute.name: name})
			variant.insert()
			self.make_price(variant.name, 10)
			colours.append(variant.name)
		return item.name, colours

	def get_routes(self) -> dict:
		"""{colour: address} of the pages of the model."""
		rows = frappe.get_all(migration.PAGE, {"item_style": self.model}, ["attribute_value", "route"])
		return {row.attribute_value.removesuffix(self.suffix).lower(): row.route for row in rows}

	def get_sheet_route(self, item_code):
		return frappe.db.get_value("Website Item", {"item_code": item_code}, "route")

	def put_on_sale_one_by_one(self) -> list[dict]:
		seen = []
		for name, item_code in zip(self.names, self.colours, strict=True):
			self.publish(item_code, route=f"lamp-{name}".lower())
			self.sync(self.model)
			seen.append(self.get_routes())
			self.sync(self.model)
			self.assertEqual(self.get_routes(), seen[-1])
		return seen

	def check_the_addresses(self, seen):
		for routes in seen:
			for colour, route in routes.items():
				self.assertEqual(route, seen[-1][colour])
				others = [name for name in ("red", "grey", "black") if name != colour and name in route]
				self.assertEqual(others, [], routes)
		self.assertEqual(set(seen[-1]), {"red", "grey", "black"})

	def test_each_colour_has_the_address_of_its_own_website_item(self):
		seen = self.put_on_sale_one_by_one()

		self.check_the_addresses(seen)
		own = {name: f"lamp-{name}{self.suffix}" for name in ("red", "grey", "black")}
		# The old shop makes the Website Item of the model with the first colour, which shares its address.
		if model := self.get_sheet_route(self.model):
			own["red"] = model.removeprefix("products/")
		self.assertEqual(seen[-1], own)
		for name, item_code in zip(self.names[1:], self.colours[1:], strict=True):
			route = self.get_sheet_route(item_code).removeprefix("products/")
			self.assertEqual(route, f"lamp-{name}".lower())

	def test_the_first_colour_on_sale_takes_the_address_of_the_model_and_keeps_it(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")

		seen = self.put_on_sale_one_by_one()

		self.check_the_addresses(seen)
		self.assertEqual(seen[-1]["red"], f"lamp-model-{self.suffix}")
		self.assertEqual(self.get_sheet_route(self.model), f"products/lamp-model-{self.suffix}")

	def test_a_model_without_an_address_takes_the_one_of_a_colour_on_sale_and_keeps_it(self):
		self.publish(self.model, route=None)

		seen = self.put_on_sale_one_by_one()

		self.check_the_addresses(seen)
		self.assertEqual(self.get_sheet_route(self.model), f"products/{seen[0]['red']}")

	def test_addresses_already_mixed_do_not_move(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		self.put_on_sale_one_by_one()
		mixed = {
			"red": f"lamp-grey{self.suffix}",
			"grey": f"lamp-{self.suffix}-2",
			"black": f"lamp-{self.suffix}",
		}
		for page in frappe.get_all(migration.PAGE, {"item_style": self.model}, ["name", "attribute_value"]):
			colour = page.attribute_value.removesuffix(self.suffix).lower()
			frappe.db.set_value(migration.PAGE, page.name, "route", f"moving-{page.name}")
			frappe.db.set_value(migration.PAGE, page.name, "route", mixed[colour])
		frappe.db.set_value("Website Item", {"item_code": self.model}, "route", f"products/{mixed['black']}")

		for _time in range(2):
			self.sync(self.model)

			self.assertEqual(self.get_routes(), mixed)
			self.assertEqual(self.get_sheet_route(self.model), f"products/{mixed['black']}")

	def test_a_colour_taken_off_leaves_the_others_where_they_are(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		before = self.put_on_sale_one_by_one()[-1]

		self.take_off(self.colours[0])
		self.sync(self.model)

		self.assertEqual(self.get_routes(), before)
		self.assertIn(
			self.get_sheet_route(self.model).removeprefix("products/"), (before["grey"], before["black"])
		)

		self.publish_again(self.colours[0])
		self.sync(self.model)

		self.assertEqual(self.get_routes(), before)

	def publish_again(self, item_code):
		frappe.db.set_value("Website Item", {"item_code": item_code}, "published", 1)

	def test_a_page_named_before_does_not_move_when_its_colour_speaks_for_the_product(self):
		self.put_on_sale_one_by_one()
		grey = {"item_style": self.model, "attribute_value": self.names[1]}
		frappe.db.set_value(migration.PAGE, grey, "route", f"lamp-{self.suffix}-2")
		self.sync(self.model)
		for item_code in (self.colours[0], self.colours[2]):
			self.take_off(item_code)

		self.sync(self.model)

		self.assertEqual(self.get_routes()["grey"], f"lamp-{self.suffix}-2")

	def test_a_new_address_given_to_the_model_goes_to_one_page_only(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		before = self.put_on_sale_one_by_one()[-1]
		new = f"lamp-new-{self.suffix}"
		self.change_address(self.model, f"products/{new}")

		self.sync(self.model)

		self.assertEqual(self.get_routes(), {**before, "red": new})
		self.assertEqual(old_addresses.get_recorded(f"products/{before['red']}"), f"/products/{new}")

	def change_address(self, item_code, route):
		website_item = frappe.get_doc("Website Item", {"item_code": item_code})
		website_item.route = route
		website_item.save()

	def test_a_new_address_given_to_a_colour_moves_its_own_page(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		before = self.put_on_sale_one_by_one()[-1]
		new = f"lamp-new-{self.suffix}"
		self.change_address(self.colours[1], f"products/{before['grey']}")

		self.change_address(self.colours[1], f"products/{new}")
		self.sync(self.model)

		self.assertEqual(self.get_routes(), {**before, "grey": new})
		self.assertIsNone(old_addresses.get_recorded(f"products/{new}"))
		self.assertEqual(old_addresses.get_recorded(f"products/{before['grey']}"), f"/products/{new}")

	def test_the_model_at_the_same_address_moves_with_the_colour(self):
		self.publish(self.model, route=None)
		before = self.put_on_sale_one_by_one()[-1]
		new = f"lamp-new-{self.suffix}"
		self.assertEqual(self.get_sheet_route(self.model), f"products/{before['red']}")
		self.change_address(self.colours[0], f"products/{before['red']}")

		self.change_address(self.colours[0], f"products/{new}")
		self.sync(self.model)

		self.assertEqual(self.get_routes(), {**before, "red": new})
		self.assertEqual(self.get_sheet_route(self.model), f"products/{new}")
		self.assertEqual(old_addresses.get_recorded(f"products/{before['red']}"), f"/products/{new}")

	def test_an_address_another_page_has_is_refused(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		before = self.put_on_sale_one_by_one()[-1]

		with self.assertRaises(frappe.ValidationError):
			self.change_address(self.model, f"products/{before['black']}")

		self.assertEqual(self.get_routes(), before)

	def test_a_form_left_open_with_an_address_another_colour_has_is_mended(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		before = self.put_on_sale_one_by_one()[-1]
		kept = f"products/{before['grey']}"
		self.change_address(self.colours[1], kept)

		self.change_address(self.colours[1], before["black"])

		self.assertEqual(self.get_sheet_route(self.colours[1]), kept)
		self.assertEqual(self.get_routes(), before)

	def test_a_rule_of_the_old_shop_no_longer_answers_for_a_page_that_is_there(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		self.publish(self.colours[0])
		self.sync(self.model)
		taken = f"products/lamp-g-{self.suffix}"
		rule = {"doctype": "Website Route Redirect", "source": re.escape(taken), "target": "/products/other"}
		rule |= {
			"parent": "Website Settings",
			"parenttype": "Website Settings",
			"parentfield": "route_redirects",
		}
		frappe.get_doc(rule).db_insert()

		self.publish(self.colours[1], route=taken)
		self.sync(self.model)

		self.assertEqual(f"products/{self.get_routes()['grey']}", taken)
		self.assertFalse(frappe.db.exists("Website Route Redirect", {"source": re.escape(taken)}))

	def test_a_page_renamed_in_the_shop_leaves_the_address_of_the_model_alone(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		self.publish(self.colours[0])
		self.sync(self.model)
		self.publish(self.colours[1], route=f"lamps/lamp-g-{self.suffix}")
		self.sync(self.model)

		website_items.write_route(self.model, f"lamps/lamp-g-{self.suffix}", f"lamp-h-{self.suffix}")

		self.assertEqual(self.get_sheet_route(self.model), f"products/lamp-model-{self.suffix}")
		self.assertEqual(self.get_sheet_route(self.colours[1]), f"products/lamp-h-{self.suffix}")

	def test_a_colour_added_later_keeps_an_address_that_names_its_category(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		self.publish(self.colours[0])
		self.sync(self.model)

		self.publish(self.colours[1], route=f"lamps/lamp-g-{self.suffix}")
		self.sync(self.model)

		self.assertEqual(self.get_routes()["grey"], f"lamps/lamp-g-{self.suffix}")

	def test_an_address_that_led_elsewhere_answers_itself_once_a_colour_takes_it(self):
		self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
		self.publish(self.colours[0])
		self.sync(self.model)
		taken = f"products/lamp-g-{self.suffix}"
		old_addresses.remember(taken, f"/products/lamp-model-{self.suffix}")
		self.assertTrue(old_addresses.get_recorded(taken))

		self.publish(self.colours[1], route=taken)
		self.sync(self.model)

		self.assertEqual(f"products/{self.get_routes()['grey']}", taken)
		self.assertIsNone(old_addresses.get_recorded(taken))

	def test_the_address_of_the_model_goes_to_the_colour_on_sale_whichever_was_made_first(self):
		for index, colour in enumerate(("red", "grey", "black")):
			with self.subTest(colour=colour):
				self.suffix = frappe.generate_hash(length=6)
				self.names = [f"{word}{self.suffix}" for word in ("Red", "Grey", "Black")]
				self.model, self.colours = self.make_model()
				self.publish(self.model, route=f"products/lamp-model-{self.suffix}")
				self.publish(self.colours[index])

				self.sync(self.model)

				self.assertEqual(self.get_routes(), {colour: f"lamp-model-{self.suffix}"})


class TestTheSitemapsAreForgottenWhenAddressesMove(FollowCase):
	def test_a_sync_forgets_the_cached_sitemaps(self):
		self.publish(self.plain)

		with patch.object(migration, "clear_sitemaps") as clear:
			self.sync(self.plain)

		clear.assert_called_once()


class TestTwoProductsMergedInTheErp(FollowCase):
	def setUp(self):
		super().setUp()
		self.kept, self.leaving = self.plain, self.make_priced_plain_item()
		for product in (self.kept, self.leaving):
			self.publish(product)
			self.sync(product)
		self.addresses = {product: self.get_address(product) for product in (self.kept, self.leaving)}
		old_addresses.remember("zz-old/leaving", self.addresses[self.leaving])
		[self.page] = [page.name for page in self.get_pages(self.leaving)]
		[self.kept_page] = [page.name for page in self.get_pages(self.kept)]

	def get_address(self, product):
		[page] = self.get_pages(product)
		return f"/products/{page.route}"

	def merge(self):
		frappe.rename_doc("Item", self.leaving, self.kept, merge=True, show_alert=False)

	def assert_leads_to_the_product_kept(self):
		for source in ("zz-old/leaving", self.addresses[self.leaving]):
			self.assertEqual(old_addresses.get_recorded(source), self.addresses[self.kept])

	def test_the_addresses_of_the_one_that_leaves_lead_to_the_one_kept(self):
		self.merge()

		self.assertFalse(frappe.db.exists("Item", self.leaving))
		self.assertFalse(frappe.db.exists("Style Attribute Variant", self.page))
		self.assert_leads_to_the_product_kept()

	def test_the_two_website_items_become_one_and_what_led_to_the_other_follows(self):
		names = {
			product: frappe.db.get_value("Website Item", {"item_code": product})
			for product in (self.leaving, self.kept)
		}
		self.assertTrue(all(names.values()))
		note = self.add("Comment", comment_type="Info", content="ZZ")
		frappe.db.set_value(
			"Comment",
			note,
			{"reference_doctype": "Website Item", "reference_name": names[self.leaving]},
		)

		self.merge()

		self.assertFalse(frappe.db.exists("Website Item", names[self.leaving]))
		self.assertEqual(frappe.db.get_value("Website Item", names[self.kept], "item_code"), self.kept)
		self.assertEqual(frappe.db.get_value("Comment", note, "reference_name"), names[self.kept])

	def test_the_two_become_one_when_no_webshop_asks_for_it(self):
		merged_products.note_pages_before_merge(None, None, self.leaving, self.kept, True)

		self.assertFalse(frappe.db.exists("Website Item", {"item_code": self.leaving}))
		self.assertTrue(frappe.db.exists("Website Item", {"item_code": self.kept}))

	def test_the_merchant_reads_it_once_the_form_has_moved_on(self):
		frappe.clear_messages()

		self.merge()

		[told] = [row for row in frappe.get_message_log() if self.get_title(self.kept_page) in row.message]
		self.assertTrue(told.alert)

	def get_title(self, page):
		return frappe.utils.escape_html(frappe.db.get_value("Style Attribute Variant", page, "display_name"))

	def test_a_page_that_sells_something_more_stays_on_sale(self):
		page = frappe.get_doc("Style Attribute Variant", self.page)
		page.append("sizes", {"size": "ZZ", "item_code": self.variants[0]})
		page.save()

		self.merge()

		self.assertTrue(frappe.db.get_value("Style Attribute Variant", self.page, "is_published"))
		self.assertEqual(old_addresses.get_recorded("zz-old/leaving"), self.addresses[self.leaving])

	def get_configurator(self, product):
		return frappe.db.get_value("Style Attribute Configurator", {"item_template": product})

	def add(self, doctype, owner=None, **values):
		name = frappe.get_doc({"doctype": doctype, **values}).insert(ignore_permissions=True).name
		if owner:
			frappe.db.set_value(doctype, name, "owner", owner)
		return name

	def make_shoppers(self):
		emails = [f"zz-r2-{frappe.generate_hash(length=8)}@example.com" for _number in range(2)]
		return [self.add("User", email=email, first_name="ZZ", send_welcome_email=0) for email in emails]

	def test_the_reviews_follow_the_product_kept_and_count(self):
		for page, owner, rating in zip(
			(self.page, self.kept_page), self.make_shoppers(), (5, 2), strict=True
		):
			item_style = frappe.db.get_value("Style Attribute Variant", page, "item_style")
			self.add(
				"Product Review", owner, variant=page, item_style=item_style, rating=rating, is_published=1
			)

		self.merge()

		reviews = frappe.get_all(
			"Product Review", {"variant": self.kept_page}, ["item_style", "rating"], order_by="rating"
		)
		self.assertEqual([(row.item_style, row.rating) for row in reviews], [(self.kept, 2), (self.kept, 5)])
		counted = frappe.db.get_value(
			"Style Attribute Variant", self.kept_page, ["review_count", "average_rating"]
		)
		self.assertEqual(counted, (2, 3.5))

	def test_a_favourite_follows_and_a_shopper_who_liked_both_has_one(self):
		first, second = self.make_shoppers()
		for user, page in ((first, self.page), (second, self.page), (second, self.kept_page)):
			self.add("Commera Wishlist Item", user=user, product=page)

		self.merge()

		liked = frappe.get_all(
			"Commera Wishlist Item", {"user": ["in", [first, second]]}, ["user", "product"]
		)
		self.assertCountEqual(
			[(row.user, row.product) for row in liked], [(first, self.kept_page), (second, self.kept_page)]
		)

	def test_a_menu_and_the_collections_hold_the_product_kept_once(self):
		leaving, kept = self.get_configurator(self.leaving), self.get_configurator(self.kept)
		menu = self.add("Commera Menu", title="ZZ R2 Menu", menu_type="Header")
		entry = self.add(
			"Commera Menu", title="ZZ", parent_commera_menu=menu, link_type="Product", link_product=leaving
		)
		alone, both = (
			self.add(
				"Commera Collection",
				title=f"ZZ R2 {frappe.generate_hash(length=6)}",
				products=[{"product": product} for product in products],
			)
			for products in ((leaving,), (leaving, kept))
		)

		self.merge()

		self.assertFalse(frappe.db.exists("Style Attribute Configurator", leaving))
		self.assertEqual(frappe.db.get_value("Commera Menu", entry, "link_product"), kept)
		for collection in (alone, both):
			rows = frappe.get_all("Collection Product", {"parent": collection}, pluck="product")
			self.assertEqual(rows, [kept])

	def test_the_products_advised_follow_and_none_is_advised_beside_itself(self):
		third, fourth = self.make_priced_plain_item(), self.make_priced_plain_item()
		pages = {}
		for product in (third, fourth):
			self.publish(product)
			self.sync(product)
			[pages[product]] = [page.name for page in self.get_pages(product)]
		self.advise(self.leaving, pages[third], pages[fourth], self.kept_page)
		self.advise(self.kept, pages[third], self.page)
		self.advise(third, self.page, self.kept_page)

		self.merge()

		self.assertEqual(self.get_advised(self.kept), [pages[third], pages[fourth]])
		self.assertEqual(self.get_advised(third), [self.kept_page])

	def advise(self, product, *pages):
		sheet = frappe.get_doc("Style Attribute Configurator", self.get_configurator(product))
		sheet.set("recommended_items", [{"item_variant": page} for page in pages])
		sheet.save()

	def get_advised(self, product):
		return frappe.get_all(
			"Recommended Variant",
			{"parent": self.get_configurator(product)},
			pluck="item_variant",
			order_by="idx asc",
		)

	def test_the_page_kept_takes_the_photos_when_it_has_none(self):
		frappe.db.delete("Website Slideshow Item", {"parent": ["in", [self.page, self.kept_page]]})
		page = frappe.get_doc("Style Attribute Variant", self.page)
		page.append("images", {"image": "/files/zz-r2.png"})
		page.save()

		self.merge()

		kept = frappe.get_doc("Style Attribute Variant", self.kept_page)
		self.assertEqual([row.image for row in kept.images], ["/files/zz-r2.png"])

	def test_the_merchant_reads_which_page_left_and_where_its_address_leads(self):
		title, kept_title = (
			frappe.db.get_value("Style Attribute Variant", page, "display_name")
			for page in (self.page, self.kept_page)
		)
		frappe.clear_messages()

		self.merge()

		said = [message for message in map(str, frappe.get_message_log()) if title in message]
		self.assertEqual(len(said), 1)
		self.assertIn(kept_title, said[0])

	def make_item_kept(self, with_page: bool) -> str:
		"""An item of the ERP the shop does not sell: it never did, or the merchant took its page off sale."""
		self.kept = self.make_priced_plain_item()
		if with_page:
			self.publish(self.kept)
			self.sync(self.kept)
			[page] = self.get_pages(self.kept)
			set_variants_published(0, [page.name])
		return self.kept

	def is_ticked(self) -> bool:
		return bool(frappe.db.get_value("Website Item", {"item_code": self.kept}, "published"))

	def read_what_is_said(self) -> str:
		title = self.get_title(self.page)
		frappe.clear_messages()
		self.merge()
		[told] = [row.message for row in frappe.get_message_log() if title in row.message]
		return told

	def test_an_item_never_sold_takes_the_page_and_the_erp_says_it_is_on_sale(self):
		self.make_item_kept(with_page=False)

		told = self.read_what_is_said()

		[page] = self.get_pages(self.kept)
		self.assertEqual((page.name, page.is_published), (self.page, 1))
		self.assertTrue(self.is_ticked())
		if frappe.get_meta("Item").has_field("published_in_website"):
			self.assertTrue(frappe.db.get_value("Item", self.kept, "published_in_website"))
		self.assertIn(frappe.db.get_value("Item", self.kept, "item_name"), told)
		self.assertIn(f'href="{self.addresses[self.leaving]}"', told)

	def test_an_item_with_an_unticked_website_item_and_no_page_is_ticked_with_its_page(self):
		self.make_item_kept(with_page=False)
		self.publish(self.kept)
		self.take_off(self.kept)

		self.merge()

		self.assertEqual([page.is_published for page in self.get_pages(self.kept)], [1])
		self.assertTrue(self.is_ticked())

	def test_an_item_taken_off_sale_stays_so_and_the_other_page_leads_to_its_category(self):
		self.make_item_kept(with_page=True)
		[own_page] = self.get_pages(self.kept)

		told = self.read_what_is_said()

		[page] = self.get_pages(self.kept)
		self.assertEqual((page.name, page.is_published), (own_page.name, 0))
		self.assertFalse(self.is_ticked())
		self.assertIn(frappe.db.get_value("Item", self.kept, "item_name"), told)
		above = category_pages.get_page_above(frappe.db.get_value("Item", self.kept, "item_group"))
		for source in ("zz-old/leaving", self.addresses[self.leaving]):
			self.assertEqual(old_addresses.get_recorded(source), above)

		self.sync(self.kept)
		self.assertEqual([page.is_published for page in self.get_pages(self.kept)], [0])

	def test_an_item_off_sale_in_one_shop_is_not_put_on_sale_by_the_page_of_another(self):
		self.make_item_kept(with_page=True)

		with patch(
			"commera.merged_products.get_shops",
			side_effect=lambda page: {"Second"} if page == self.page else {"Main"},
		):
			self.merge()

		self.assertEqual([page.is_published for page in self.get_pages(self.kept)], [0])

	def test_two_items_off_sale_put_nothing_on_sale_and_say_nothing(self):
		self.make_item_kept(with_page=False)
		set_variants_published(0, [self.page])
		title = self.get_title(self.page)
		frappe.clear_messages()

		self.merge()

		self.assertEqual([page.is_published for page in self.get_pages(self.kept)], [0])
		self.assertFalse(self.is_ticked())
		self.assertFalse([row for row in frappe.get_message_log() if title in row.message])

	def test_a_page_sold_in_another_shop_stays_on_sale(self):
		with patch(
			"commera.merged_products.get_shops",
			side_effect=lambda page: {"Second"} if page == self.page else {"Main"},
		):
			self.merge()

		self.assertTrue(frappe.db.get_value("Style Attribute Variant", self.page, "is_published"))
