# //// Neoffice — added file (no upstream equivalent)

# The page of a bundle: its parts, what each costs alone, what the bundle really saves, and the stock of the scarcest.

from unittest.mock import call, patch

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe.tests import UnitTestCase

from commera.catalog.stock import get_available_stock
from commera.sdk import catalog
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog.product_bundle import describe_bundle, describe_bundles


class TestSaving(UnitTestCase):
	def test_a_saving_is_said_only_when_the_parts_cost_more(self):
		parts = [{"price": 24.0}, {"price": 32.0}]

		self.assertEqual(describe_bundle(parts, 49)["saving"], 7)
		self.assertEqual(describe_bundle(parts, 49)["separately"], 56)
		for price in (56, 60, None):
			bundle = describe_bundle(parts, price)
			self.assertEqual((bundle["saving"], bundle["separately"]), (None, None), price)

	def test_a_part_not_sold_alone_leaves_nothing_to_compare(self):
		bundle = describe_bundle([{"price": 24.0}, {"price": None}], 10)

		self.assertEqual((bundle["saving"], bundle["separately"]), (None, None))


class BundleCase(IsolatedOnboarding):
	"""`self.bundle` is sold on a page of its own: one carafe and four glasses, each with a page."""

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.carafe, self.glass, self.bundle = (self.make_plain_item() for _ in range(3))
		frappe.db.set_value("Item", self.bundle, "is_stock_item", 0)
		self.pages = {
			item_code: self.make_style_attribute_variant({"One Size": item_code}, item_code)
			for item_code in (self.carafe, self.glass, self.bundle)
		}
		for item_code, price in ((self.carafe, 24), (self.glass, 8), (self.bundle, 49)):
			self.set_price(item_code, price)
			frappe.db.set_value("Style Attribute Variant", self.pages[item_code].name, "is_published", 1)
		self.pack = frappe.new_doc("Product Bundle")
		self.pack.new_item_code = self.bundle
		self.pack.append("items", {"item_code": self.carafe, "qty": 1})
		self.pack.append("items", {"item_code": self.glass, "qty": 4})
		self.pack.insert()

	def put_in_stock(self, item_code, quantity):
		get_or_make_bin(item_code, self.warehouse)
		frappe.db.set_value(
			"Bin", {"item_code": item_code, "warehouse": self.warehouse}, "actual_qty", quantity
		)

	def get_product(self, **values):
		return {**catalog.get_product(self.pages[self.bundle].route), **values}

	def describe(self, product=None):
		return describe_bundles(product or self.get_product(), {"show_reference": 1})[self.bundle]


class TestBundlePage(BundleCase):
	def test_each_part_has_its_quantity_its_page_and_its_price_alone(self):
		bundle = self.describe()

		carafe, glasses = bundle["parts"]
		self.assertEqual((carafe["quantity"], carafe["price"]), ("1", 24))
		self.assertEqual((glasses["quantity"], glasses["price"]), ("4", 32))
		self.assertEqual(glasses["detail"], f"Ref. {self.glass}")
		self.assertIn(self.pages[self.glass].route.split("/")[-1], glasses["url"])
		self.assertEqual((bundle["separately"], bundle["saving"]), (56, 7))

	def test_a_part_without_a_page_in_this_shop_has_no_link_and_no_price(self):
		frappe.db.set_value("Style Attribute Variant", self.pages[self.glass].name, "is_published", 0)

		bundle = self.describe()

		glasses = bundle["parts"][1]
		self.assertEqual((glasses["url"], glasses["price"]), (None, None))
		self.assertTrue(glasses["title"])
		self.assertIsNone(bundle["saving"])

	def test_a_part_sold_by_the_box_is_priced_by_the_piece(self):
		self.sell_by_the_box(self.glass, 4)

		self.assertEqual(self.describe()["parts"][1]["price"], 8)

	def test_an_ordinary_product_says_nothing_of_it(self):
		product = catalog.get_product(self.pages[self.glass].route)

		self.assertEqual(describe_bundles(product, {}), {})

	def sell_by_the_box(self, item_code, pieces):
		if not frappe.db.exists("UOM", "Box"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Box"}).insert()
		item = frappe.get_doc("Item", item_code)
		item.append("uoms", {"uom": "Box", "conversion_factor": pieces})
		item.sales_uom = "Box"
		item.save()
		frappe.db.set_value("Item Price", {"item_code": item_code}, "uom", "Box")

	def test_there_are_as_many_as_the_scarcest_part_allows(self):
		self.put_in_stock(self.carafe, 6)
		self.put_in_stock(self.glass, 9)

		self.assertEqual(get_available_stock(self.bundle, self.warehouse)["stock_qty"], 2)

	def test_a_part_kept_in_pieces_and_sold_by_the_box_counts_its_pieces(self):
		self.sell_by_the_box(self.glass, 4)
		self.put_in_stock(self.carafe, 6)
		self.put_in_stock(self.glass, 8)

		self.assertEqual(get_available_stock(self.bundle, self.warehouse)["stock_qty"], 2)

	def test_a_bundle_that_changes_is_read_again(self):
		self.pack.items[1].qty = 6

		with patch("commera.storefront.cache.bump_epochs") as bump:
			self.pack.save()

		self.assertIn(call("catalog"), bump.mock_calls)


class TestBundleHtml(BundleCase):
	def test_the_page_shows_the_parts_and_the_saving_under_the_price(self):
		html = render_section(self.get_product())

		price, contents = html.index("You save"), html.index("What this bundle contains")
		self.assertLess(price, contents)
		self.assertLess(contents, html.index("add_to_cart()"))
		self.assertIn("4 \N{MULTIPLICATION SIGN}", html)
		self.assertIn("Bought separately", html)

	def test_no_saving_is_shown_where_there_is_none(self):
		frappe.db.set_value("Item Price", {"item_code": self.bundle}, "price_list_rate", 60)

		html = render_section(self.get_product())

		self.assertIn("What this bundle contains", html)
		self.assertNotIn("You save", html)
		self.assertNotIn("Bought separately", html)

	def test_a_price_a_shop_hides_is_not_read_on_the_parts(self):
		with patch("commera.guest_gates.hides_prices", return_value=True):
			html = render_section(self.get_product())

		self.assertIn("What this bundle contains", html)
		for price in ("24.00", "32.00", "56.00", "You save"):
			self.assertNotIn(price, html)

	def test_the_name_of_a_part_is_never_read_as_html(self):
		frappe.db.set_value("Item", self.glass, "item_name", "<b>Glass</b>")
		frappe.db.set_value(
			"Style Attribute Variant", self.pages[self.glass].name, "display_name", "<b>G</b>"
		)

		html = render_section(self.get_product())

		self.assertNotIn("<b>G", html)
