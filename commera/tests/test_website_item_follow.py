# //// Neoffice — added file (no upstream equivalent)

# The shop follows the Website Item, behind `commera_website_item_sync`: a product is made, published and
# withdrawn as its Website Item is published, changed or taken off. Commera's own pages are a working copy.

from unittest.mock import patch

import frappe

from commera import old_addresses
from commera.tests.test_webshop_migration import MigrationCase
from commera.tests.webshop_catalog_support import keys_on
from commera.webshop_catalog import follow, migration

FOLLOW_JOB = "commera.webshop_catalog.follow.sync_product"


class FollowCase(MigrationCase):
	def sync(self, product, *keys):
		with keys_on("website_item_sync", *keys):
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

	def make_coloured_template(self):
		"""A template of two axes, colour and size, with the sizes A and B of the colour A."""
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
		for value in ("A", "B"):
			variant = create_variant(item.name, {colour: "A", size: value})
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

		with keys_on("migration"):
			migration.rollback(["pages"])

		self.assertFalse(
			frappe.db.exists(
				"Color Size Item", {"item_code": second, "parenttype": "Style Attribute Variant"}
			)
		)
		self.assertTrue(
			frappe.db.exists("Color Size Item", {"item_code": first, "parenttype": "Style Attribute Variant"})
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
	KEYS = ("descriptions", "tabs", "videos")

	def setUp(self):
		super().setUp()
		self.publish(self.plain, short_description="Solid oak", web_long_description="<p>Made to last</p>")
		self.edit(
			tabs=[{"label": "Care", "content": "<p>Wash</p>"}, {"label": "Size", "content": "<p>Wide</p>"}]
		)
		self.sync(self.plain, *self.KEYS)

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
		self.sync(self.plain, *self.KEYS)

	def get_blocks(self):
		return [
			(block.block_type, block.title, block.content)
			for block in frappe.get_all(
				"Commera Product Block",
				filters={"parent": self.plain},
				fields=["block_type", "title", "content"],
				order_by="idx",
			)
		]

	def test_a_new_description_follows(self):
		self.edit(web_long_description="<p>Built to last</p>")

		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Built to last</p>"
		)

	def test_an_edited_tab_follows(self):
		self.edit(
			tabs=[{"label": "Care", "content": "<p>Rinse</p>"}, {"label": "Size", "content": "<p>Wide</p>"}]
		)

		self.assertEqual(self.get_blocks(), [("Tab", "Care", "<p>Rinse</p>"), ("Tab", "Size", "<p>Wide</p>")])

	def test_a_tab_taken_off_the_website_item_goes(self):
		self.edit(tabs=[{"label": "Size", "content": "<p>Wide</p>"}])

		self.assertEqual(self.get_blocks(), [("Tab", "Size", "<p>Wide</p>")])

	def test_all_the_tabs_taken_off_leave_none(self):
		self.edit(tabs=[])

		self.assertEqual(self.get_blocks(), [])

	def test_an_unchanged_website_item_rewrites_nothing(self):
		names = frappe.get_all("Commera Product Block", filters={"parent": self.plain}, pluck="name")

		self.sync(self.plain, *self.KEYS)

		self.assertEqual(
			frappe.get_all("Commera Product Block", filters={"parent": self.plain}, pluck="name"), names
		)

	def test_a_kind_whose_key_is_off_is_left_alone(self):
		item = frappe.get_doc("Item", self.plain)
		item.append("custom_product_blocks", {"block_type": "Offer", "title": "Own offer"})
		item.save()

		self.edit(tabs=[])

		self.assertEqual(self.get_blocks(), [("Offer", "Own offer", None)])


class TestTheAddressStaysTheWebsiteItems(FollowCase):
	"""Google, the sitemap and the product feed already hold the address the Website Item has."""

	ROUTE = "products/oak-table-x7k2q"

	def setUp(self):
		super().setUp()
		self.publish(self.plain, route=self.ROUTE)

	def get_route(self, product=None):
		return frappe.db.get_value("Style Attribute Variant", {"item_style": product or self.plain}, "route")

	def test_a_page_keeps_the_address_of_its_website_item(self):
		self.sync(self.plain)

		self.assertEqual(self.get_route(), "oak-table-x7k2q")

	def test_the_address_wins_over_the_name_when_both_keys_are_on(self):
		self.sync(self.plain, "slug_from_name")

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

		self.run_migration("redirects", keys=("website_item_sync",))

		self.assertIsNone(old_addresses.get_recorded(self.ROUTE))

	def test_the_product_feed_of_the_webshop_is_not_redirected_while_it_is_on(self):
		with patch.object(migration, "is_webshop_feed_on", return_value=True):
			self.run_migration("redirects", keys=("website_item_sync",))

		self.assertIsNone(old_addresses.get_recorded("feeds/google.xml"))

	def test_the_product_feed_leads_to_commera_when_the_webshop_one_is_off(self):
		with patch.object(migration, "is_webshop_feed_on", return_value=False):
			self.run_migration("redirects")

		self.assertEqual(old_addresses.get_recorded("feeds/google.xml"), "/feeds/google-merchant.xml")


class TestTheWebsiteItemTakesTheAddressOfItsPage(FollowCase):
	"""The sitemap, the product feed and IndexNow read the Website Item's address: it is where Commera answers."""

	NESTED = "products/chairs/oak-table-x7k2q"

	def setUp(self):
		super().setUp()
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
		self.run_migration("products", "pages", "publication", keys=("website_item_sync",))
		self.assertNotEqual(self.get_website_route(), self.NESTED)

		with keys_on("migration"):
			migration.rollback(["pages"])

		self.assertEqual(self.get_website_route(), self.NESTED)

	def test_without_the_key_the_website_item_keeps_its_address(self):
		self.run_migration("products", "pages", "publication", "redirects")

		self.assertEqual(self.get_website_route(), self.NESTED)


class TestTheSitemapsAreForgottenWhenAddressesMove(FollowCase):
	def test_a_sync_forgets_the_cached_sitemaps(self):
		self.publish(self.plain)

		with patch.object(migration, "clear_sitemaps") as clear:
			self.sync(self.plain)

		clear.assert_called_once()

	def test_a_run_without_the_key_leaves_them(self):
		self.publish(self.plain)

		with patch.object(migration, "clear_sitemaps") as clear:
			self.run_migration("products", "pages")

		clear.assert_not_called()
