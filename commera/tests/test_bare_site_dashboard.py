# //// Neoffice — added file (no upstream equivalent)
from datetime import date
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import frappe15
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

	def test_every_link_of_commera_points_at_a_doctype_this_bench_has(self):
		"""Frappe's test runner and the desk both stop on a link to a doctype the bench does not have."""
		modules = frappe.get_all("Module Def", {"app_name": "commera"}, pluck="name")
		missing = []
		for doctype in frappe.get_all("DocType", {"module": ("in", modules)}, pluck="name"):
			meta = frappe.get_meta(doctype)
			for df in meta.get_link_fields() + meta.get_table_fields():
				if not frappe.db.exists("DocType", df.options):
					missing.append(f"{doctype}.{df.fieldname} -> {df.options}")
		self.assertEqual(missing, [])

	def test_the_discount_campaign_is_plain_text_without_the_utm_doctype(self):
		real_exists = frappe.db.exists

		def exists(dt, *args, **kwargs):
			return False if args and args[0] == "UTM Campaign" else real_exists(dt, *args, **kwargs)

		def campaign_fieldtype():
			return frappe.get_meta("Commera Discount").get_field("campaign").fieldtype

		self.addCleanup(frappe.clear_cache, doctype="Commera Discount")
		with patch.object(frappe.db, "exists", exists):
			frappe15.adapt_campaign_link()
		self.assertEqual(campaign_fieldtype(), "Data")
		# where the doctype is there, upstream's link comes back
		frappe15.adapt_campaign_link()
		self.assertEqual(campaign_fieldtype(), "Link" if real_exists("DocType", "UTM Campaign") else "Data")
