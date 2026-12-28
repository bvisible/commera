# //// Neoffice — added file (no upstream equivalent): ERPNext 16 moved the default warehouse of Stock Settings to the Company.
"""The default warehouse on ERPNext 15 (Stock Settings) and on ERPNext 16 (Company).

On 16 the read of the old place is refused aloud (« Field default_warehouse does not exist on Stock Settings »): the page of a new
product and the booking of the shop's stock stopped there. Nothing is written: the two engines are played by their definitions.
"""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.webshop_catalog import stock


def _engine(*with_the_field):
	"""``frappe.get_meta`` of an engine whose ``with_the_field`` doctypes carry ``default_warehouse``."""
	return lambda doctype, *args, **kwargs: SimpleNamespace(
		has_field=lambda fieldname: fieldname == "default_warehouse" and doctype in with_the_field
	)


class TestTheDefaultWarehouseIsReadWhereErpnextKeepsIt(IntegrationTestCase):
	def test_erpnext_15_says_it_in_the_stock_settings(self):
		with (
			patch.object(frappe, "get_meta", _engine("Stock Settings")),
			patch.object(frappe.db, "get_single_value", return_value="Stores - 15") as single,
		):
			self.assertEqual(stock.get_stock_default_warehouse(), "Stores - 15")
		single.assert_called_once_with("Stock Settings", "default_warehouse")

	def test_erpnext_16_says_it_on_the_company_and_the_old_place_is_not_read(self):
		with (
			patch.object(frappe, "get_meta", _engine("Company")),
			patch.object(frappe.db, "get_single_value", side_effect=AssertionError("read on 16")),
			patch.object(frappe.defaults, "get_user_default", return_value="Company X"),
			patch.object(frappe, "get_cached_value", return_value="Stores - 16") as cached,
		):
			self.assertEqual(stock.get_stock_default_warehouse(), "Stores - 16")
		cached.assert_called_once_with("Company", "Company X", "default_warehouse")

	def test_the_one_of_another_company_is_not_the_one_of_this_company(self):
		with (
			patch.object(frappe, "get_meta", _engine("Stock Settings")),
			patch.object(frappe.db, "get_single_value", return_value="Stores - 15"),
			patch.object(frappe, "get_cached_value", return_value="Company X"),
		):
			self.assertEqual(stock.get_stock_default_warehouse("Company X"), "Stores - 15")
			self.assertIsNone(stock.get_stock_default_warehouse("Company Y"))
		with (
			patch.object(frappe, "get_meta", _engine("Company")),
			patch.object(frappe, "get_cached_value", return_value="Stores - 16") as cached,
		):
			self.assertEqual(stock.get_stock_default_warehouse("Company Y"), "Stores - 16")
		cached.assert_called_once_with("Company", "Company Y", "default_warehouse")

	def test_a_site_without_a_company_has_no_default_warehouse(self):
		with (
			patch.object(frappe, "get_meta", _engine("Company")),
			patch.object(frappe.defaults, "get_user_default", return_value=None),
			patch.object(frappe.defaults, "get_global_default", return_value=None),
		):
			self.assertIsNone(stock.get_stock_default_warehouse())

	def test_the_engine_of_this_site_answers(self):
		"""Whatever ERPNext this site runs, the read goes through: no field is missing where it looks."""
		stock.get_stock_default_warehouse()
