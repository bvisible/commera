# //// Neoffice — added file (no upstream equivalent)

# The shop follows the Website Item, behind `commera_website_item_sync`: a product is made, published and
# withdrawn as its Website Item is published, changed or taken off. Commera's own pages are a working copy.

from unittest.mock import patch

import frappe

from commera.tests.test_webshop_migration import MigrationCase
from commera.tests.webshop_catalog_support import keys_on
from commera.webshop_catalog import follow

FOLLOW_JOB = "commera.webshop_catalog.follow.sync_product"


class FollowCase(MigrationCase):
	def sync(self, product):
		with keys_on("website_item_sync"):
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

	def test_a_deleted_website_item_withdraws_its_product(self):
		website_item = self.make_website_item(self.plain, published=1)
		self.sync(self.plain)

		frappe.delete_doc("Website Item", website_item.name, force=True)
		self.own_website_items.remove(website_item.name)
		self.sync(self.plain)

		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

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

	def test_with_the_key_off_nothing_is_made(self):
		self.publish(self.plain)

		follow.sync_product(self.plain)

		self.assertEqual(self.get_pages(self.plain), [])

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
	def queued(self, *, keys=("website_item_sync",), **website_item):
		with keys_on(*keys), patch.object(frappe, "enqueue") as enqueue:
			self.make_website_item(**website_item)
		return enqueue

	def test_saving_a_website_item_queues_its_product(self):
		enqueue = self.queued(item_code=self.plain, published=1)

		enqueue.assert_called_once()
		self.assertEqual(enqueue.call_args.args[0], FOLLOW_JOB)
		self.assertEqual(enqueue.call_args.kwargs["product"], self.plain)

	def test_the_website_item_of_a_variant_queues_its_template(self):
		enqueue = self.queued(item_code=self.variants[0], published=1)

		self.assertEqual(enqueue.call_args.kwargs["product"], self.template)

	def test_the_job_waits_for_the_save_to_be_committed(self):
		enqueue = self.queued(item_code=self.plain, published=1)

		self.assertTrue(enqueue.call_args.kwargs["enqueue_after_commit"])

	def test_deleting_a_website_item_queues_its_product(self):
		website_item = self.make_website_item(self.plain, published=1)

		with keys_on("website_item_sync"), patch.object(frappe, "enqueue") as enqueue:
			frappe.delete_doc("Website Item", website_item.name, force=True)

		self.own_website_items.remove(website_item.name)
		ours = [call for call in enqueue.call_args_list if call.args[0] == FOLLOW_JOB]
		self.assertEqual([call.kwargs["product"] for call in ours], [self.plain])

	def test_with_the_key_off_nothing_is_queued(self):
		with patch.object(frappe, "enqueue") as enqueue:
			self.make_website_item(self.plain, published=1)

		enqueue.assert_not_called()
