# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over from one that struck no price through sells at one list, the ERP's: a product has one price there. The
merchant who typed two saw the second written over the first, at the tills too, and the price to strike through was gone."""

from unittest.mock import patch

import frappe

from commera.api.admin import catalog as catalog_api
from commera.api.admin import sample_products
from commera.catalog import products
from commera.tests.test_the_welcome_before_the_takeover import FORMER, MERCHANT, SOLD_AT, WelcomeCase


class TestAShopThatSellsAtOneList(WelcomeCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(FORMER, "compare_at_price_list", None)
		self.welcome()
		self.take_over()
		self.assertEqual(self.get_lists(), (self.sells, self.sells))

	def type_prices(self, original, price):
		"""Each screen where the merchant types a price beside the one struck through."""
		page = self.get_page()[0]
		size = {"item_code": self.plain, "default_rate": original, "sale_rate": price}
		return {
			"the sizes of a page": lambda: catalog_api.save_product_prices(page, [size]),
			"a page": lambda: catalog_api.set_variant_price(page, original, price),
			"every page of a product": lambda: catalog_api.save_all_variant_values(
				self.plain, original, price
			),
		}

	def set_price_back(self):
		own = {"item_code": self.plain, "price_list": self.sells}
		frappe.db.set_value("Item Price", own, "price_list_rate", SOLD_AT)

	def test_a_price_to_strike_through_is_refused_and_nothing_is_written(self):
		for where, type_them in self.type_prices(50, 30).items():
			with self.subTest(where):
				self.set_price_back()
				with self.run_as(MERCHANT):
					self.assertRaisesRegex(frappe.ValidationError, "one price list", type_them)
				self.assertEqual(self.read_price(self.sells), SOLD_AT)

	def test_one_price_is_written_as_ever(self):
		"""The editor sends it twice: nothing is struck through."""
		for price, where in enumerate(self.type_prices(0, 0), start=30):
			with self.subTest(where):
				with self.run_as(MERCHANT):
					self.type_prices(price, price)[where]()
				self.assertEqual(self.read_price(self.sells), price)

	def test_a_new_product_is_refused_before_it_is_made(self):
		"""One of many sizes is priced by a job, after the merchant's answer: it is refused before the job."""
		category = frappe.db.get_value("Item", self.plain, "item_group")
		sizes = {"attribute": "Size", "values": ["S", "M"]}
		for threshold, options in ((100, None), (100, [sizes]), (0, [sizes])):
			with (
				self.subTest(threshold=threshold, options=options),
				patch.object(products, "ASYNC_VARIANT_THRESHOLD", threshold),
				patch.object(products, "enqueue_product_variants") as later,
				self.run_as(MERCHANT),
			):
				new = {"category": category, "options": options, "price": 50, "sale_price": 30}
				title = f"ZZ One Price {frappe.generate_hash(length=6)}"
				with self.assertRaisesRegex(frappe.ValidationError, "one price list"):
					catalog_api.create_product(title, **new)
				later.assert_not_called()

	def test_the_demo_products_come_at_the_price_they_sell_at(self):
		with self.run_as(MERCHANT):
			created = sample_products.load_sample_products()["created"]

		self.assertTrue(created)
		prices = {row["name"]: row["sale_price"] for row in sample_products.FASHION_PRODUCTS}
		for row in created:
			sizes = frappe.get_all("Item", {"variant_of": row["item_template"]}, pluck="name")
			filters = {"item_code": ("in", [row["item_template"], *sizes]), "price_list": self.sells}
			rates = set(frappe.get_all("Item Price", filters, pluck="price_list_rate"))
			profile = sample_products.get_price_profile()
			self.assertEqual(
				rates, {sample_products.to_local_price(prices[row["title"]], profile)}, row["title"]
			)
