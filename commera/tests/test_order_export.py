# //// Neoffice — added file (no upstream equivalent)
"""The shopper's order as a spreadsheet, behind `commera_order_export`: their own order, nobody else's."""

from io import BytesIO
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase
from openpyxl import load_workbook

from commera import order_export
from commera.api.storefront import orders
from commera.shop_themes.orders_view import build_order_detail_view
from commera.tests.test_admin_orders import ITEM_RATE, make_test_sales_order
from commera.tests.test_order_access import make_website_user
from commera.tests.webshop_catalog_support import keys_on
from commera.themes.commera_standard.pages.account.orders import detail

STARTER_THEME = Path(__file__).resolve().parents[1] / "themes" / "commera_standard"
STAFF = "zz-staff-export@example.com"


def read_sheet():
	"""The rows of the file the last download put in the response."""
	return [list(row) for row in load_workbook(BytesIO(frappe.response["filecontent"])).active.values]


class TestOrderExport(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.response.clear)
		self.shopper = make_website_user()
		self.other = make_website_user()
		self.sales_order = make_test_sales_order()
		self.sales_order.db_set("owner", self.shopper)

	def test_with_the_key_off_nobody_downloads_anything(self):
		frappe.set_user(self.shopper)

		with self.assertRaises(frappe.PermissionError):
			orders.download_order_xlsx(self.sales_order.name)
		self.assertNotIn("filecontent", frappe.response)

	def test_with_the_key_on_the_shopper_downloads_their_order_as_a_spreadsheet(self):
		frappe.set_user(self.shopper)

		with keys_on("order_export"):
			orders.download_order_xlsx(self.sales_order.name)

		self.assertEqual(frappe.response["type"], "binary")
		self.assertEqual(frappe.response["filename"], f"{self.sales_order.name}.xlsx")
		rows = read_sheet()
		header, line = rows[0], rows[1]
		self.assertEqual(header[:2], ["Item Code", "Item Name"])
		self.assertEqual(header[-5:], ["Barcode", "Quantity", "UOM", "Rate", "Amount"])
		self.assertEqual(line[0], self.sales_order.items[0].item_code)
		self.assertEqual((line[-4], line[-2], line[-1]), (2, ITEM_RATE, 2 * ITEM_RATE))
		summary = {row[0]: row[1] for row in rows[2:] if row and row[0]}
		self.assertEqual(summary["Order number"], self.sales_order.name)
		self.assertEqual(summary["Customer"], self.sales_order.customer_name)
		self.assertEqual(summary["Currency"], self.sales_order.currency)
		self.assertEqual(summary["Grand Total"], self.sales_order.grand_total)

	def test_the_file_says_what_the_order_page_says_for_status_and_total(self):
		"""Seen on osiris: the file gave the ERP status and the unrounded total, the page the shopper's wording."""
		rounded = round(self.sales_order.grand_total) + 0.05
		self.sales_order.db_set(
			{"rounded_total": rounded, "rounding_adjustment": rounded - self.sales_order.grand_total}
		)
		frappe.set_user(self.shopper)

		with keys_on("order_export"):
			label = build_order_detail_view(self.sales_order.name)["badge"]["label"]
			orders.download_order_xlsx(self.sales_order.name)

		summary = {row[0]: row[1] for row in read_sheet()[2:] if row and row[0]}
		self.assertEqual(summary["Status"], label)
		self.assertNotEqual(summary["Status"], self.sales_order.status)
		self.assertEqual(summary["Grand Total"], rounded)
		self.assertAlmostEqual(
			summary["Rounding Adjustment"], rounded - self.sales_order.grand_total, places=2
		)

	def test_no_staff_field_leaves_in_the_file(self):
		frappe.set_user(self.shopper)

		with keys_on("order_export"):
			orders.download_order_xlsx(self.sales_order.name)

		cells = {str(cell) for row in read_sheet() for cell in row if cell not in (None, "")}
		for leaked in (self.shopper, self.sales_order.company, self.sales_order.owner, "Administrator"):
			self.assertNotIn(leaked, cells)

	def test_another_shopper_a_visitor_and_a_staff_account_get_nothing(self):
		if not frappe.db.exists("User", STAFF):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": STAFF,
					"first_name": "ZZ Staff",
					"send_welcome_email": 0,
					"roles": [{"role": "Sales User"}],
				}
			).insert(ignore_permissions=True)

		with keys_on("order_export"):
			for user in (self.other, STAFF):
				frappe.set_user(user)
				with self.subTest(user=user), self.assertRaises(frappe.DoesNotExistError):
					orders.download_order_xlsx(self.sales_order.name)
			frappe.set_user("Guest")
			with self.assertRaises(frappe.PermissionError):
				orders.download_order_xlsx(self.sales_order.name)
			frappe.set_user(self.shopper)
			with self.assertRaises(frappe.DoesNotExistError):
				orders.download_order_xlsx("SO-DOES-NOT-EXIST")

		self.assertNotIn("filecontent", frappe.response)

	def test_the_endpoint_is_a_get_for_a_signed_in_shopper_only(self):
		function = orders.download_order_xlsx

		self.assertIn(function, frappe.whitelisted)
		self.assertNotIn(function, frappe.guest_methods)
		self.assertEqual(frappe.allowed_http_methods_for_whitelisted_func[function], ["GET"])

	def test_the_order_page_offers_the_download_to_its_owner_only_with_the_key_on(self):
		owner = {"is_owner": True, "order": {"name": self.sales_order.name}}
		visitor = {"is_owner": False, "order": {"name": self.sales_order.name}}

		self.assertIsNone(detail.get_order_export_url(owner))
		with keys_on("order_export"):
			url = detail.get_order_export_url(owner)
			self.assertTrue(url.startswith("/api/method/commera.api.storefront.orders.download_order_xlsx?"))
			self.assertIn(self.sales_order.name, url)
			self.assertIsNone(detail.get_order_export_url(visitor))

	def test_the_order_page_shows_the_link_only_when_it_has_one(self):
		source = (STARTER_THEME / "pages/account/orders/detail.html").read_text()

		self.assertIn("{% if order_export_url %}", source)
		self.assertIn("(1 if order_export_url else 0)", source)
		self.assertEqual(order_export.DOWNLOAD_METHOD, "commera.api.storefront.orders.download_order_xlsx")
