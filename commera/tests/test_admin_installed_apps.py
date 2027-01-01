from unittest.mock import patch  # //// Neoffice

import frappe
import payments  # //// Neoffice
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase

from commera.api.admin.settings import get_installed_apps

SHOPPER = "installed-apps-shopper@example.com"


class TestAdminInstalledApps(IntegrationTestCase):
	def test_lists_only_the_apps_the_shop_is_made_of(self):
		# //// Neoffice — upstream lists every app of the site; here they are all installed, switched on or off.
		with patch(
			"frappe.get_installed_apps", return_value=["frappe", "erpnext", "commera", "payments", "kamra"]
		):
			apps = {app["name"]: app for app in get_installed_apps()}

		# //// Neoffice — as above
		self.assertEqual(set(apps), {"payments"})
		self.assertEqual(apps["payments"]["version"], payments.__version__)

	def test_apps_are_sorted_by_name(self):
		titles = [app["title"].casefold() for app in get_installed_apps()]
		self.assertEqual(titles, sorted(titles))

	def test_a_shopper_cannot_read_the_list(self):
		create_user(SHOPPER, "Customer")
		with self.set_user(SHOPPER), self.assertRaises(frappe.PermissionError):
			get_installed_apps()
