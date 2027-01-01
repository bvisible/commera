# //// Neoffice — added file (no upstream equivalent): the dashboard's settings of the store and supplier stocks.
"""The acts are played by a merchant (Commera Admin, no System Manager): `Webshop Settings` is written by System
Manager only, and these methods write its stock fields for them, and nothing else."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin import stock_sources
from commera.doctype_owner import is_doctype_loadable
from commera.platform.roles import COMMERA_ADMIN

MERCHANT = "stock-merchant@example.com"
SHOPPER = "stock-shopper@example.com"


def make_user(email: str, *roles: str):
	if frappe.db.exists("User", email):
		return
	user = frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": "Stock", "send_welcome_email": 0}
	).insert(ignore_permissions=True)
	if roles:
		user.add_roles(*roles)


class TestStockSettingsAccess(IntegrationTestCase):
	def test_a_shopper_is_refused(self):
		make_user(SHOPPER)

		with self.set_user(SHOPPER), self.assertRaises(frappe.PermissionError):
			stock_sources.get_stock_settings()

	def test_without_the_webshop_app_the_tab_says_so(self):
		make_user(MERCHANT, COMMERA_ADMIN)

		with patch.object(stock_sources, "is_available", return_value=False), self.set_user(MERCHANT):
			self.assertIs(stock_sources.get_stock_settings()["available"], False)
			with self.assertRaisesRegex(frappe.ValidationError, "Webshop"):
				stock_sources.save_stock_switches(enable_multi_warehouse=1)


class TestStockSourceValues(IntegrationTestCase):
	def test_a_negative_delay_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "cannot be negative"):
			stock_sources.read_source_values({"lead_time_days": -7})


@unittest.skipUnless(is_doctype_loadable("Webshop Settings"), "this site has no settings of the shop")
class TestStockSettings(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		make_user(MERCHANT, COMMERA_ADMIN)
		self.store = self.create_warehouse("Stock Settings Store")
		self.supplier = self.create_warehouse("Stock Settings Supplier")
		settings = frappe.get_doc("Webshop Settings")
		settings.enable_multi_warehouse = 0
		settings.set("warehouse_sources", [])
		settings.save(ignore_permissions=True)
		self.addCleanup(frappe.clear_document_cache, "Webshop Settings", "Webshop Settings")

	def create_warehouse(self, label: str) -> str:
		company = frappe.db.get_value("Company", {}, "name")
		existing = frappe.db.get_value("Warehouse", {"warehouse_name": label, "company": company})
		if existing:
			return existing
		return (
			frappe.get_doc({"doctype": "Warehouse", "warehouse_name": label, "company": company})
			.insert(ignore_permissions=True)
			.name
		)

	def test_a_merchant_lists_a_stock_and_sells_from_it(self):
		with self.set_user(MERCHANT):
			stock_sources.save_stock_source(
				self.supplier, display_label="Supplier", is_supplier_source=1, lead_time_days=5
			)
			screen = stock_sources.save_stock_switches(enable_multi_warehouse=1)

		self.assertEqual(screen["enable_multi_warehouse"], 1)
		row = screen["sources"][0]
		self.assertEqual(
			(row["warehouse"], row["display_label"], row["is_supplier_source"], row["lead_time_days"]),
			(self.supplier, "Supplier", 1, 5),
		)

	def test_a_merchant_chooses_how_a_supplier_purchase_is_made_and_the_holidays_that_do_not_count(self):
		# //// Neoffice — the old shop let the merchant set these two; the engine still reads them in the webshop's settings.
		holidays = frappe.get_doc(
			{
				"doctype": "Holiday List",
				"holiday_list_name": "Stock Settings Holidays",
				"from_date": "2099-01-01",
				"to_date": "2099-12-31",
			}
		).insert(ignore_permissions=True)

		with self.set_user(MERCHANT):
			start = stock_sources.get_stock_settings()
			screen = stock_sources.save_stock_switches(
				procurement_mode="Material Request", delivery_holiday_list=holidays.name
			)

		self.assertEqual(start["procurement_mode_options"], ["Purchase Order", "Material Request"])
		self.assertEqual(screen["procurement_mode"], "Material Request")
		self.assertEqual(screen["delivery_holiday_list"], holidays.name)
		self.assertIn(holidays.name, screen["holiday_lists"])
		self.assertEqual(
			frappe.db.get_single_value("Webshop Settings", "procurement_mode"), "Material Request"
		)
		with self.set_user(MERCHANT):
			cleared = stock_sources.save_stock_switches(delivery_holiday_list="")
		self.assertEqual(cleared["delivery_holiday_list"], "")

	def test_a_purchase_mode_or_a_holiday_list_that_does_not_exist_is_refused(self):
		with self.set_user(MERCHANT):
			with self.assertRaisesRegex(frappe.ValidationError, "purchase order or a material request"):
				stock_sources.save_stock_switches(procurement_mode="Whatever")
			with self.assertRaisesRegex(frappe.ValidationError, "does not exist"):
				stock_sources.save_stock_switches(delivery_holiday_list="No Such Holidays")

	def test_a_new_stock_takes_the_name_of_its_warehouse(self):
		with self.set_user(MERCHANT):
			screen = stock_sources.save_stock_source(self.store)

		self.assertEqual(screen["sources"][0]["display_label"], "Stock Settings Store")

	def test_only_the_stock_fields_are_written(self):
		company = frappe.db.get_single_value("Webshop Settings", "company")

		with self.set_user(MERCHANT):
			stock_sources.save_stock_source(self.store)
			stock_sources.save_stock_switches(enable_multi_warehouse=1, company="Somewhere Else")

		self.assertEqual(frappe.db.get_single_value("Webshop Settings", "company"), company)

	def test_changing_a_stock_keeps_the_fields_the_screen_does_not_show(self):
		settings = frappe.get_doc("Webshop Settings")
		settings.append(
			"warehouse_sources",
			{
				"warehouse": self.store,
				"display_label": "Store",
				"lead_time_mode": "Periodic",
				"handling_days": 3,
			},
		)
		settings.save(ignore_permissions=True)

		with self.set_user(MERCHANT):
			stock_sources.save_stock_source(self.store, display_label="Our store")

		row = frappe.get_doc("Webshop Settings").warehouse_sources[0]
		self.assertEqual(
			(row.display_label, row.lead_time_mode, row.handling_days), ("Our store", "Periodic", 3)
		)

	def test_removing_the_last_stock_switches_the_several_stocks_off(self):
		with self.set_user(MERCHANT):
			stock_sources.save_stock_source(self.store)
			stock_sources.save_stock_switches(enable_multi_warehouse=1)
			screen = stock_sources.delete_stock_source(self.store)

		self.assertEqual((screen["sources"], screen["enable_multi_warehouse"]), ([], 0))

	def test_a_product_is_sold_from_the_stocks_the_merchant_chooses(self):
		item = self.create_website_item()
		with self.set_user(MERCHANT):
			stock_sources.save_stock_source(self.supplier, display_label="Supplier")
			stock_sources.save_stock_switches(enable_multi_warehouse=1)

			chosen = stock_sources.save_product_stock_sources(item, "Custom", [self.supplier])
			self.assertEqual((chosen["mode"], chosen["warehouses"]), ("Custom", [self.supplier]))

			store_only = stock_sources.save_product_stock_sources(item, "Off", [self.supplier])
			self.assertEqual((store_only["mode"], store_only["warehouses"]), ("Off", []))

			with self.assertRaisesRegex(frappe.ValidationError, "listed in the settings"):
				stock_sources.save_product_stock_sources(item, "Custom", [self.store])

	def create_website_item(self) -> str:
		code = f"STOCK-SETTINGS-{frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{"doctype": "Website Item", "item_code": code, "web_item_name": code, "published": 1}
		).insert(ignore_permissions=True)
		return code
