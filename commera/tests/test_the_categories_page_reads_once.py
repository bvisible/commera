# //// Neoffice — added file (no upstream equivalent)
"""The categories page counts all its categories from one read of the products: a shop of 230 categories opened it in a minute."""

from unittest.mock import patch

import frappe

from commera.sdk import catalog
from commera.storefront.cache import bump_epochs
from commera.tests.test_category_pages import CategoryCase
from commera.webshop_catalog import listing
from commera.webshop_catalog.fields import install_fields

PAGE, COLLECTION = listing.PAGE, listing.COLLECTION
# What the page still reads once its counts are kept: its slides.
FEW = 5


class CategoriesPageCase(CategoryCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("image_focus", "category_slideshow", "categories_page", "ranking")
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def setUp(self):
		super().setUp()
		for title in (self.tents, self.chairs):
			self.list_under(frappe.db.get_value(COLLECTION, {"title": title}), listing.CATEGORY_GROUP)
		self.refresh()

	def list_under(self, collection, group):
		frappe.db.set_value(COLLECTION, collection, listing.GROUP_FIELD, group)

	def select(self, title, *pages):
		"""A selection of products the merchant lists under « Collections »."""
		selection = self.make_collection(f"{title} {self.suffix}", pages[0])
		for page in pages[1:]:
			selection.append("products", {"product": frappe.db.get_value(PAGE, page, "configurator")})
		selection.save(ignore_permissions=True)
		self.list_under(selection.name, listing.COLLECTION_GROUP)
		return selection

	def picture(self, page, image, focus=None):
		doc = frappe.get_doc(PAGE, page)
		doc.append("images", {"image": image})
		doc.save(ignore_permissions=True)
		frappe.db.set_value(PAGE, page, listing.FOCUS_FIELD, focus)

	def tile_of(self, handle):
		self.refresh()
		groups = listing.get_categories_page()["groups"]
		tiles = [tile for group in groups for tile in group["tiles"]]
		return next((tile for tile in tiles if tile["url"].endswith(f"category={handle}")), None)

	def count_reads(self) -> int:
		reads, run = [], frappe.db.sql

		def note(*args, **kwargs):
			reads.append(args)
			return run(*args, **kwargs)

		with patch.object(frappe.db, "sql", new=note):
			listing.get_categories_page()
		return len(reads)


class TestACardSaysWhatItsListShows(CategoriesPageCase):
	def assert_card_is_its_list(self, handle, count):
		tile = self.tile_of(handle)
		listed = catalog.list_products(collection=handle, page_size=1, in_stock=listing.opens_in_stock())
		collection, first = catalog.get_collection(handle), listed["products"][0]

		self.assertEqual((tile["count"], listed["total"]), (count, count))
		self.assertEqual(tile["title"], collection["title"])
		self.assertEqual(tile["image"], collection["image"] or first["image"])
		self.assertEqual(tile["position"], None if collection["image"] else first.get("image_position"))
		return tile

	def test_a_category_shows_its_own_products_and_one_above_its_whole_branch(self):
		self.picture(self.tents_page, "/files/tent.jpg", "Left")
		self.picture(self.chairs_page, "/files/chair.jpg")
		self.list_under(self.make_collection(self.parent, self.chairs_page).name, listing.CATEGORY_GROUP)

		self.assertEqual(
			self.assert_card_is_its_list(self.handle_of(self.tents), 1)["position"], "left center"
		)
		self.assert_card_is_its_list(self.handle_of(self.chairs), 1)
		self.assert_card_is_its_list(self.handle_of(self.parent), 2)

	def test_the_picture_is_that_of_the_product_its_list_opens_on(self):
		self.picture(self.tents_page, "/files/tent.jpg")
		self.picture(self.chairs_page, "/files/chair.jpg")
		handle = self.select("Summer", self.tents_page, self.chairs_page).route_slug

		for ahead, image in ((self.tents_page, "tent"), (self.chairs_page, "chair")):
			with self.subTest(ahead=image):
				frappe.db.set_value(
					PAGE, {"name": ["in", [self.tents_page, self.chairs_page]]}, "custom_ranking", 0
				)
				frappe.db.set_value(PAGE, ahead, "custom_ranking", 5)
				self.assertIn(image, self.assert_card_is_its_list(handle, 2)["image"])

	def test_the_picture_of_the_category_comes_before_that_of_a_product(self):
		self.picture(self.tents_page, "/files/tent.jpg", "Left")
		frappe.db.set_value("Item Group", self.tents, "image", "/files/category.jpg")

		tile = self.assert_card_is_its_list(self.handle_of(self.tents), 1)

		self.assertIn("category.jpg", tile["image"])

	def test_a_list_with_nothing_to_show_draws_no_card(self):
		handle = self.handle_of(self.tents)
		self.assertIsNotNone(self.tile_of(handle))

		frappe.db.set_value(PAGE, self.tents_page, "is_published", 0)

		self.assertIsNone(self.tile_of(handle))


class TestItIsReadOnce(CategoriesPageCase):
	def test_more_categories_ask_for_no_more_reads(self):
		self.count_reads()  # what a first page alone loads
		self.refresh()
		few = self.count_reads()
		for place in range(8):
			self.select(f"Selection {place}", self.tents_page)
		self.refresh()

		self.assertLessEqual(self.count_reads(), few + 1)

	def test_the_counts_are_kept_until_the_catalogue_or_the_stock_changes(self):
		frappe.flags.enable_storefront_cache_in_test = True
		self.addCleanup(frappe.flags.pop, "enable_storefront_cache_in_test", None)
		# What this test wrote is not committed, and an answer is not kept while a change waits for its commit.
		frappe.local._commera_sf_dirty_domains = set()
		listing.get_categories_page()

		self.assertLessEqual(self.count_reads(), FEW)
		for domain in ("catalog", "stock", "shop"):
			with self.subTest(domain=domain):
				bump_epochs(domain, immediate=True)
				self.assertGreater(self.count_reads(), FEW)
