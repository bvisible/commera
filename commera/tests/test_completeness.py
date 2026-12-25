# //// Neoffice — added file (no upstream equivalent)
"""What each product still lacks, by weight, and the « To complete » tab that lists and counts them. Played by the shop's
admin, who is no System Manager."""

from unittest.mock import patch

import frappe

from commera.api.admin import catalog
from commera.api.admin.google_readiness import get_google_readiness
from commera.catalog import completeness, google_readiness
from commera.tests.guest_gate_support import CUSTOMER
from commera.tests.shop_sheet_support import say, use_sheets
from commera.tests.test_admin_shops import ShopScreenCase
from commera.webshop_catalog import shop_sheet


class ProductsCase(ShopScreenCase):
	"""The published product of the fixtures at SALE_PRICE, one ready to go online, and one without a price."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		self.online = self.variant.item_style
		self.ready = self.make_product("ZZ Bulk Ready", price=40)
		self.unpriced = self.make_product("ZZ Bulk Unpriced")

	def make_product(self, title: str, **values) -> str:
		product = catalog.create_product(title=title, category=self.variant.item_group, **values)["name"]
		# Every test makes these names again: the rollback leaves the cached Item, with the category of the test before.
		self.addCleanup(frappe.clear_document_cache, "Item", product)
		return product

	def use_feed(self, on: bool):
		chosen = {"on": on, "token": "", "second_hand": True}
		feed = patch.object(completeness.feed, "get_settings", return_value=chosen)
		feed.start()
		self.addCleanup(feed.stop)


class TestWhatAProductLacks(ProductsCase):
	def setUp(self):
		super().setUp()
		self.use_feed(on=True)

	def points(self, product: str) -> list:
		return [row["point"] for row in completeness.get_points([product])[product]]

	def give_photo(self, product: str, image: str = "/files/zz-bulk.png"):
		for page in frappe.get_all(completeness.PAGE, filters={"item_style": product}, pluck="name"):
			doc = frappe.get_doc(completeness.PAGE, page)
			doc.append("images", {"image": image})
			doc.save(ignore_permissions=True)

	def test_each_point_is_named_with_its_weight_and_goes_once_filled(self):
		self.assertEqual(
			[
				(row["point"], row["weight"])
				for row in completeness.get_points([self.unpriced])[self.unpriced]
			],
			[
				("price", "blocks"),
				("photo", "to_complete"),
				("description", "to_complete"),
				("barcode", "advice"),
				("google_category", "advice"),
			],
		)

		item = frappe.get_doc("Item", self.unpriced)
		item.description = "<p>A cotton tablecloth.</p>"
		item.save()
		shop_sheet.write_item(self.unpriced, {"google_product_category": "Home & Garden > Linens"})
		for code in catalog.get_size_item_codes(self.unpriced):
			frappe.get_doc(
				{"doctype": "Item Barcode", "parent": code, "parenttype": "Item", "parentfield": "barcodes"}
				| {"barcode": "7612345678900", "idx": 1}
			).db_insert()
		self.give_photo(self.unpriced)
		catalog.save_all_variant_values(self.unpriced, default_rate=12)

		self.assertEqual(self.points(self.unpriced), [])

	def test_the_name_repeated_as_a_description_is_no_description(self):
		frappe.db.set_value("Item", self.ready, "description", "<p>ZZ Bulk Ready</p>")

		self.assertIn("description", self.points(self.ready))

	def test_the_short_text_printed_under_the_title_is_a_text(self):
		for text, is_missing in (("ZZ Bulk Ready", True), ("  ", True), ("A bowl turned by hand.", False)):
			say(self.ready, short_description=text)
			with self.subTest(text):
				self.assertEqual("description" in self.points(self.ready), is_missing)
				self.assertEqual("description" in completeness.get_lacks()[self.ready], is_missing)

	def test_a_photo_google_cannot_read_is_no_photo_as_in_the_feed(self):
		self.give_photo(self.ready, "/private/files/zz-bulk.png")

		self.assertIn("photo", self.points(self.ready))

	def test_no_advice_while_the_feed_is_off_or_the_product_kept_out(self):
		shop_sheet.write_item(self.ready, {"exclude_from_google_shopping": 1})
		self.assertNotIn("barcode", self.points(self.ready))

		self.use_feed(on=False)
		self.assertNotIn("barcode", self.points(self.unpriced))

	def test_no_advice_for_a_gift_card_that_google_does_not_take(self):
		self.use_feed(True)
		self.assertIn("google_category", self.points(self.ready))

		with patch.object(completeness, "get_card_items", return_value={self.ready}):
			self.assertNotIn("google_category", self.points(self.ready))
			self.assertNotIn("barcode", self.points(self.ready))

	def test_a_price_on_request_is_not_a_missing_price(self):
		with patch("commera.webshop_catalog.storefront.get_on_request_item_codes", lambda codes: set(codes)):
			self.assertNotIn("price", self.points(self.unpriced))

	def test_a_product_that_only_lacks_advice_is_not_to_complete(self):
		frappe.db.set_value("Item", self.ready, "description", "<p>A handmade bowl.</p>")
		self.give_photo(self.ready)

		self.assertEqual(self.points(self.ready), ["barcode", "google_category"])
		self.assertNotIn(self.ready, completeness.get_products_to_complete())
		self.assertIn(self.unpriced, completeness.get_products_to_complete())

	def test_the_tab_lists_and_counts_them_without_the_archived_ones(self):
		page = catalog.get_products(search="ZZ Bulk", disabled=0, to_complete=1)
		self.assertEqual(set(self.names_of(page)), {self.ready, self.unpriced})
		self.assertEqual((page["total"], catalog.count_products_to_complete(search="ZZ Bulk")), (2, 2))
		lacks = {row["name"]: row["to_complete"] for row in page["products"]}
		self.assertEqual(lacks[self.unpriced], ["price", "photo", "description"])

		catalog.update_product(self.unpriced, disabled=1)

		page = catalog.get_products(search="ZZ Bulk", disabled=0, to_complete=1)
		self.assertEqual(self.names_of(page), [self.ready])
		self.assertEqual(catalog.count_products_to_complete(search="ZZ Bulk"), 1)

	def test_the_list_never_waits_for_the_count(self):
		with patch("commera.catalog.listing.get_products_to_complete", side_effect=AssertionError):
			page = catalog.get_products(search="ZZ Bulk")

		self.assertNotIn("to_complete", page["tab_counts"])

	def test_what_is_kept_follows_the_price_that_was_missing(self):
		frappe.db.set_value("Item", self.unpriced, "description", "<p>A handmade bowl.</p>")
		self.give_photo(self.unpriced)
		frappe.flags.enable_storefront_cache_in_test = True
		self.addCleanup(frappe.flags.pop, "enable_storefront_cache_in_test", None)
		self.addCleanup(frappe.cache.delete_value, completeness.CACHE_KEY)
		self.assertIn(self.unpriced, completeness.get_products_to_complete())

		catalog.save_all_variant_values(self.unpriced, default_rate=12)

		self.assertNotIn(self.unpriced, completeness.get_products_to_complete())

	def names_of(self, page: dict) -> list:
		return [row["name"] for row in page["products"]]


class TestFoundOnGoogle(ProductsCase):
	"""« Be found on Google »: the products on sale, what each lacks, and those that share a title."""

	def setUp(self):
		super().setUp()
		self.use_feed(on=False)
		self.twin = self.make_product("ZZ Bulk Twin", price=40)
		for product in (self.ready, self.twin):
			frappe.db.set_value("Item", product, "description", "<p>A handmade bowl.</p>")
			self.put_online(product)

	def put_online(self, product: str, **values):
		frappe.db.set_value(completeness.PAGE, {"item_style": product}, {"is_published": 1, **values})

	def rows(self, point: str | None = None) -> dict:
		with patch.object(google_readiness, "SHOWN_PRODUCTS", 10000):
			return {row["product"]: row for row in get_google_readiness(point)["products"]}

	def test_only_products_on_sale_are_counted_and_listed(self):
		before = get_google_readiness()
		self.assertNotIn(self.unpriced, self.rows())
		self.assertEqual(self.rows()[self.ready]["points"], ["photo"])

		self.put_online(self.unpriced)

		after = get_google_readiness()
		self.assertEqual((after["total"], after["ready"]), (before["total"] + 1, before["ready"]))
		self.assertEqual(after["counts"]["description"], before["counts"]["description"] + 1)
		self.assertEqual(self.rows()[self.unpriced]["points"], ["photo", "description"])
		self.assertIn(self.unpriced, self.rows("description"))
		self.assertNotIn(self.ready, self.rows("description"))

	def test_two_products_with_one_title_name_each_other(self):
		self.put_online(self.twin, display_name="ZZ bulk READY")
		self.put_online(self.ready, display_name="ZZ Bulk Ready")

		rows = self.rows("title")

		self.assertEqual(rows[self.ready]["same_as"], "ZZ Bulk Twin")
		self.assertEqual(rows[self.twin]["same_as"], "ZZ Bulk Ready")
		self.assertIn(self.ready, completeness.get_products_to_complete())

	def test_the_title_written_for_engines_tells_two_apart_or_makes_them_one(self):
		self.put_online(self.twin, display_name="ZZ Bulk Ready", meta_title="ZZ Another")
		self.assertNotIn(self.ready, self.rows("title"))

		self.put_online(self.twin, display_name="ZZ Bulk Twin", meta_title="ZZ Bulk Ready")
		self.assertIn(self.ready, self.rows("title"))

	def test_a_draft_or_a_used_unit_shares_its_title_with_nobody(self):
		self.put_online(self.twin, display_name="ZZ Bulk Ready", is_published=0)
		self.assertNotIn(self.ready, self.rows("title"))

		self.put_online(self.twin)
		self.assertIn(self.ready, self.rows("title"))
		with patch.object(completeness, "get_conditions", lambda codes: {self.twin: "Used"}):
			self.assertNotIn(self.ready, self.rows("title"))
			self.assertNotIn(self.twin, self.rows("title"))

	def test_what_is_already_done_is_true_of_this_shop(self):
		place = {
			"address": {"addressLocality": "Sion"},
			"openingHoursSpecification": [{}],
		}
		with patch.object(google_readiness.neo_seo, "store_nodes", return_value=[place]):
			self.assertIn("store", get_google_readiness()["already_done"])
		with patch.object(google_readiness.neo_seo, "store_nodes", return_value=[]):
			self.assertNotIn("store", get_google_readiness()["already_done"])
		with patch.object(google_readiness.guest_gates, "hides_public_prices", return_value=True):
			self.assertNotIn("offers", get_google_readiness()["already_done"])

	def test_a_customer_reads_nothing(self):
		frappe.set_user(CUSTOMER)

		self.assertRaises(frappe.PermissionError, get_google_readiness)
