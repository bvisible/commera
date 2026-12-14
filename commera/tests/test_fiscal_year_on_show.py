# //// Neoffice — added file (no upstream equivalent): the General settings name the year, not a raw list.
import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin.settings import read_fiscal_year
from commera.tests.test_admin_orders import ensure_fiscal_year


class TestFiscalYearOnShow(IntegrationTestCase):
	def test_the_year_today_falls_in_is_read_by_its_name(self):
		ensure_fiscal_year()
		company = frappe.db.get_value("Company", {}, "name")

		year = read_fiscal_year(company)

		self.assertIsInstance(year, str)
		self.assertTrue(frappe.db.exists("Fiscal Year", year), year)
