# //// Neoffice — added file (no upstream equivalent)
from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin.discounts import get_editor_options
from commera.api.admin.inventory import get_inventory
from commera.api.admin.settings import read_fiscal_year


class TestDashboardOnABareSite(IntegrationTestCase):
	"""A site that has no store warehouse, no fiscal year or no UTM doctype yet still answers the dashboard."""

	def test_inventory_lists_without_a_store_warehouse(self):
		with patch("commera.api.admin.inventory.get_ecommerce_warehouse", return_value=None):
			self.assertIn("rows", get_inventory())

	def test_a_day_outside_every_fiscal_year_has_none(self):
		with patch("commera.api.admin.settings.getdate", return_value=date(1900, 1, 1)):
			self.assertIsNone(read_fiscal_year("Any company"))

	def test_discount_options_without_the_utm_doctype_have_no_campaigns(self):
		real_get_all, real_exists = frappe.get_all, frappe.db.exists

		def get_all(doctype, *args, **kwargs):
			if doctype == "UTM Campaign":
				raise frappe.db.TableMissingError("DocType", doctype)
			return real_get_all(doctype, *args, **kwargs)

		def exists(dt, *args, **kwargs):
			return False if args and args[0] == "UTM Campaign" else real_exists(dt, *args, **kwargs)

		with patch.object(frappe, "get_all", get_all), patch.object(frappe.db, "exists", exists):
			self.assertEqual(get_editor_options()["campaigns"], [])
