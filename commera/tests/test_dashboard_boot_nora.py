# //// Neoffice — added file (no upstream equivalent): the boot flag of the dashboard's Nora entry.
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase

from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.www import commera as dashboard

STORE_ADMIN = "dashboard-nora-admin@example.com"
STORE_STAFF = "dashboard-nora-staff@example.com"
OTHER_ROLE = "dashboard-nora-sales@example.com"


class TestDashboardNoraEntry(IntegrationTestCase):
	def setUp(self):
		create_user(STORE_ADMIN, COMMERA_ADMIN)
		create_user(STORE_STAFF, COMMERA_USER)
		create_user(OTHER_ROLE, "Sales User")

	def can_use_nora(self, user: str, *, nora_installed: bool = True, active: bool = True) -> bool:
		others = [app for app in frappe.get_installed_apps() if app != "nora"]
		apps = [*others, "nora"] if nora_installed else others
		with (
			self.set_user(user),
			patch.object(frappe, "get_installed_apps", return_value=apps),
			patch("commera.dormant.is_active", return_value=active),
		):
			return dashboard.can_use_nora()

	def test_a_store_admin_on_a_site_with_nora_gets_the_entry(self):
		self.assertTrue(self.can_use_nora(STORE_ADMIN))

	def test_a_site_without_the_nora_app_gets_no_entry(self):
		self.assertFalse(self.can_use_nora(STORE_ADMIN, nora_installed=False))

	def test_a_store_user_who_is_not_an_admin_gets_no_entry(self):
		self.assertFalse(self.can_use_nora(STORE_STAFF))

	def test_an_account_with_other_roles_and_no_commera_role_gets_no_entry(self):
		self.assertFalse(self.can_use_nora(OTHER_ROLE))

	def test_a_switched_off_app_leaves_no_entry_even_for_an_admin(self):
		self.assertFalse(self.can_use_nora(STORE_ADMIN, active=False))

	def test_the_boot_carries_the_flag_the_sidebar_reads(self):
		# The answer of can_use_nora is the boot's flag, whatever it says: patched whole, so that a site without the nora
		# app on its path (the CI of this app) never has frappe look for its hooks.
		for answer in (True, False):
			with (
				self.subTest(answer=answer),
				self.set_user(STORE_ADMIN),
				patch.object(frappe.db, "commit"),
				patch.object(dashboard, "can_use_nora", return_value=answer),
			):
				self.assertIs(dashboard.get_boot().can_use_nora, answer)
