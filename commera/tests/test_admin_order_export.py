# //// Neoffice — added file (no upstream equivalent)
"""The merchant's export of the orders: the same orders and words as the Orders screen, read with the reader's rights."""

import csv
import datetime
from io import BytesIO, StringIO
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils.data import getdate
from openpyxl import load_workbook

from commera.api.admin import order_export
from commera.api.admin.order_export import download_orders, get_export_count
from commera.api.admin.orders import get_orders
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE
from commera.tests.test_admin_orders import ITEM_RATE, make_test_sales_order
from commera.tests.test_order_access import make_website_user

MERCHANT = "zz-order-export@example.com"
LONG_AGO = "1999-03-0"


def read_sheet() -> list[list]:
	return [list(row) for row in load_workbook(BytesIO(frappe.response["filecontent"])).active.values]


def read_text() -> list[list]:
	return list(csv.reader(StringIO(frappe.response["filecontent"].decode("utf-8-sig"))))


class TestAdminOrderExport(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.response.clear)
		create_user(MERCHANT, COMMERA_ADMIN)
		# A period no other order of the site is in.
		self.first = self.make_order(f"{LONG_AGO}1")
		self.last = self.make_order(f"{LONG_AGO}9")
		self.make_order("1999-03-10")
		self.make_order(f"{LONG_AGO}5", order_type="Sales")
		self.period = {"from_date": f"{LONG_AGO}1", "to_date": f"{LONG_AGO}9"}
		frappe.set_user(MERCHANT)

	def make_order(self, day, order_type=STORE_ORDER_TYPE):
		order = make_test_sales_order(order_type)
		order.db_set("transaction_date", day)
		return order

	def test_a_period_holds_its_first_and_its_last_day_and_the_websites_orders_only(self):
		self.assertEqual(get_export_count(**self.period)["count"], 2)

		download_orders(**self.period)

		self.assertEqual([row[0] for row in read_sheet()[1:]], [self.last.name, self.first.name])
		self.assertEqual(frappe.response["filename"], "Orders 1999-03-01 1999-03-09.xlsx")

	def test_an_order_reads_as_on_the_screen(self):
		self.first.db_set("contact_email", "essais+export@neoemail.ch")
		on_screen = get_orders(search=self.first.name)["orders"][0]

		download_orders(search=self.first.name)

		header, row = read_sheet()
		said = dict(zip(header, row, strict=True))
		self.assertEqual(said["Order number"], self.first.name)
		self.assertEqual(getdate(said["Date"]), datetime.date(1999, 3, 1))
		self.assertEqual(said["Customer"], on_screen["customer"])
		self.assertEqual(said["Email"], "essais+export@neoemail.ch")
		self.assertEqual(said["Payment"], on_screen["payment_state"]["label"])
		self.assertEqual(said["Shipping"], on_screen["state"]["label"])
		self.assertEqual(
			(said["Units"], said["Total"], said["Currency"]), (2, on_screen["total"], on_screen["currency"])
		)

	def test_a_row_per_item_says_what_was_bought(self):
		download_orders(per="item", **self.period)

		header, *rows = read_sheet()
		self.assertEqual(len(rows), 2)
		said = dict(zip(header, rows[1], strict=True))
		line = self.first.items[0]
		self.assertEqual(
			(said["Order number"], said["Item Code"], said["Quantity"], said["Rate"], said["Amount"]),
			(self.first.name, line.item_code, 2, ITEM_RATE, 2 * ITEM_RATE),
		)

	def test_the_screens_search_and_tab_narrow_the_file(self):
		self.last.db_set("status", "Closed")

		download_orders(status="closed", conditions=self.in_period())
		self.assertEqual([row[0] for row in read_sheet()[1:]], [self.last.name])

		download_orders(status="closed", search=self.first.name)
		self.assertEqual(len(read_sheet()), 1)

	def in_period(self):
		return [["transaction_date", "between", [self.period["from_date"], self.period["to_date"]]]]

	def test_the_text_file_says_the_same_rows(self):
		download_orders(**self.period)
		sheet = read_sheet()
		download_orders(file_format="csv", **self.period)
		text = read_text()

		self.assertEqual(frappe.response["filename"], "Orders 1999-03-01 1999-03-09.csv")
		self.assertEqual(text[0], sheet[0])
		self.assertEqual([row[0] for row in text], [row[0] for row in sheet])
		self.assertEqual(text[1][1], "1999-03-09")

	def test_a_name_typed_as_a_formula_is_not_run_by_the_spreadsheet(self):
		self.first.db_set("customer_name", '=HYPERLINK("http://example.com")')

		download_orders(search=self.first.name)
		cell = load_workbook(BytesIO(frappe.response["filecontent"])).active["C2"]
		self.assertEqual((cell.data_type, cell.value), ("s", '=HYPERLINK("http://example.com")'))

		download_orders(file_format="csv", search=self.first.name)
		self.assertTrue(read_text()[1][2].startswith("'="))

	def test_every_order_is_in_the_file_past_one_batch(self):
		with patch.object(order_export, "BATCH", 1):
			download_orders(**self.period)

		self.assertEqual(len(read_sheet()), 3)

	def test_too_many_orders_ask_for_a_shorter_period(self):
		with (
			patch.object(order_export, "EXPORT_LIMIT", 1),
			self.assertRaisesRegex(frappe.ValidationError, "shorter period"),
		):
			download_orders(**self.period)

	def test_a_period_without_its_two_days_is_refused(self):
		for period in (
			{"from_date": "1999-03-01"},
			{"to_date": "1999-03-01"},
			{"from_date": "1999-03-09", "to_date": "1999-03-01"},
		):
			with self.subTest(period=period), self.assertRaises(frappe.ValidationError):
				download_orders(**period)

	def test_an_unknown_file_is_refused(self):
		for wrong in ({"per": "customer"}, {"file_format": "pdf"}, {"sort_by": "owner"}, {"status": "all"}):
			with self.subTest(wrong=wrong), self.assertRaises(frappe.ValidationError):
				download_orders(**wrong)

	def test_a_shopper_and_a_visitor_take_no_order_out(self):
		for person in (make_website_user(), "Guest"):
			frappe.set_user(person)
			with self.subTest(person=person):
				self.assertRaises(frappe.PermissionError, download_orders, **self.period)
				self.assertRaises(frappe.PermissionError, get_export_count, **self.period)
			frappe.set_user("Administrator")

	def test_orders_the_reader_may_not_see_are_not_in_the_file(self):
		frappe.set_user("Administrator")
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": MERCHANT,
				"allow": "Customer",
				"for_value": self.first.customer,
			}
		).insert(ignore_permissions=True)
		frappe.set_user(MERCHANT)

		self.assertEqual(get_export_count(**self.period)["count"], 1)
		download_orders(**self.period)

		self.assertEqual([row[0] for row in read_sheet()[1:]], [self.first.name])
