# //// Neoffice — added file (no upstream equivalent)
"""What sold best over a period, one row per product (analytics/best_sellers.py)."""

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils.data import getdate

from commera import shop
from commera.analytics.best_sellers import get_best_sellers
from commera.api.admin import analytics, shop_reports
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE
from commera.tests.shop_support import TRADE_SHOP
from commera.tests.test_old_shop_promises import make_order

MERCHANT = "best-sellers-merchant@example.com"
SHOPPER = "best-sellers-shopper@example.com"
# Years no real order is in: the clone holds a real shop.
NOW = (getdate("2041-02-01"), getdate("2041-02-28"))
BEFORE = (getdate("2041-01-04"), getdate("2041-01-31"))


class TestBestSellers(
	IntegrationTestCase
):  # role-check: ok the orders are the decor, only the reading is tested
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")

	def sell(
		self,
		qty,
		net,
		*,
		date=NOW[0],
		product=None,
		gross=None,
		per_box=1,
		order_type=STORE_ORDER_TYPE,
		**order,
	) -> str:
		"""An order of one line, and the item it sold; `product` makes that item one of its sizes."""
		sales_order = make_order()
		values = {"order_type": order_type, "transaction_date": date, **order}
		frappe.db.set_value("Sales Order", sales_order.name, values)
		amounts = {
			"qty": qty,
			"stock_qty": qty * per_box,
			"base_net_amount": net,
			"base_amount": gross or net,
		}
		line = sales_order.items[0]
		frappe.db.set_value("Sales Order Item", line.name, amounts)
		if product:
			frappe.db.set_value("Item", line.item_code, "variant_of", product)
		return line.item_code

	def read(self, **kwargs) -> dict:
		return get_best_sellers(NOW, BEFORE, **kwargs)

	def ranking(self, **kwargs) -> list:
		return [row["product"] for row in self.read(**kwargs)["products"]]

	def test_the_most_sold_by_amount_then_by_quantity(self):
		board = self.sell(2, 300)
		glass = self.sell(40, 120)

		self.assertEqual(self.ranking(), [board, glass])
		self.assertEqual(self.ranking(sort_by="units"), [glass, board])

	def test_the_sizes_of_a_product_are_one_row(self):
		shirt = self.sell(1, 50)
		self.sell(3, 150, product=shirt)
		self.sell(1, 180)

		report = self.read()

		self.assertEqual(report["total"], 2)
		self.assertEqual(report["products"][0]["product"], shirt)
		self.assertEqual(report["products"][0]["units"]["value"], 4)
		self.assertEqual(report["products"][0]["revenue"]["value"], 200)

	def test_a_box_counts_the_units_it_holds(self):
		wine = self.sell(2, 240, per_box=6)
		glass = self.sell(5, 25)

		self.assertEqual(self.ranking(sort_by="units"), [wine, glass])
		self.assertEqual(self.read()["products"][0]["units"]["value"], 12)

	def test_an_amount_is_what_the_lines_brought_once_the_discounts_are_off(self):
		self.sell(1, 80, gross=100)

		self.assertEqual(self.read()["products"][0]["revenue"]["value"], 80)

	def test_each_product_is_read_next_to_the_period_before(self):
		mug = self.sell(6, 60)
		self.sell(4, 45, date=BEFORE[1], product=mug)
		self.sell(9, 900, date=getdate("2041-03-01"))

		[row] = self.read()["products"]

		self.assertEqual(row["units"], {"value": 6, "previous": 4})
		self.assertEqual(row["revenue"], {"value": 60, "previous": 45})

	def test_only_the_shop_s_orders_count(self):
		"""The orders of the other figures of the page: neither an order of the desk nor one that was cancelled."""
		self.sell(5, 500, order_type="Sales")
		self.sell(5, 500, docstatus=2)
		sold = self.sell(1, 10)

		self.assertEqual(self.ranking(), [sold])

	def test_the_list_is_short_and_says_how_many_were_sold(self):
		for amount in (10, 20, 30):
			self.sell(1, amount)

		report = self.read(limit=2)

		self.assertEqual([row["revenue"]["value"] for row in report["products"]], [30, 20])
		self.assertEqual(report["total"], 3)

	def test_a_shop_reads_what_it_sold(self):
		if not frappe.get_meta("Sales Order").has_field(shop.STAMP_FIELD):
			self.skipTest("an order says its shop with the theme's field")
		here = self.sell(1, 10, **{shop.STAMP_FIELD: TRADE_SHOP})
		self.sell(1, 99, **{shop.STAMP_FIELD: "ZZ Other Shop"})

		self.assertEqual(self.ranking(website_profile=TRADE_SHOP), [here])

	def test_the_whole_report_follows_the_shop(self):
		if not frappe.get_meta("Sales Order").has_field(shop.STAMP_FIELD):
			self.skipTest("an order says its shop with the theme's field")
		self.sell(1, 10, date=getdate(), **{shop.STAMP_FIELD: TRADE_SHOP})

		report = analytics.get_revenue_report(days=7, website_profile=TRADE_SHOP)

		self.assertEqual(report["stats"]["orders"]["value"], 1)
		self.assertGreaterEqual(analytics.get_revenue_report(days=7)["stats"]["orders"]["value"], 1)

	def test_the_merchant_reads_it_and_a_shopper_does_not(self):
		create_user(MERCHANT, COMMERA_ADMIN)
		create_user(SHOPPER, "Customer")

		frappe.set_user(MERCHANT)
		self.assertIn("products", shop_reports.get_best_sellers(days=7, sort_by="units"))
		frappe.set_user(SHOPPER)
		with self.assertRaises(frappe.PermissionError):
			shop_reports.get_best_sellers(days=7)

	def test_a_sort_that_does_not_exist_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.read(sort_by="profit")
