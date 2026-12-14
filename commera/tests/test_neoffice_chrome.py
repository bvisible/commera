# //// Neoffice — added file (no upstream equivalent)
"""The dashboard asks for Neoffice's chrome only where neoffice_theme is installed."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.www import commera as dashboard


class TestNeofficeChromeBoot(IntegrationTestCase):
	def test_the_boot_says_whether_neoffice_theme_is_installed(self):
		with self.set_user("Administrator"), patch.object(frappe.db, "commit"):
			boot = dashboard.get_boot()

		self.assertIs(boot.neoffice_theme, "neoffice_theme" in frappe.get_installed_apps())
