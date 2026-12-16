# //// Neoffice — added file (no upstream equivalent)
"""The buttons of Commera Settings that write into the ERP are not for whoever can read the settings."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import today

from commera.tests.test_shipping_rule_services import get_account, get_company

ACTIONS = ("install_demo_data", "publish_all_items", "sync_item_group_mapping_to_ecommerce_items")


class TestSettingsActions(IntegrationTestCase):
	def setUp(self):
		self.settings = frappe.get_doc("Commera Settings")
		self.addCleanup(frappe.set_user, "Administrator")

	def make_reader(self) -> str:
		email = f"reader-{frappe.generate_hash(length=8)}@example.com"
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Reader", "send_welcome_email": 0}
		).insert(ignore_permissions=True)
		user.add_roles("Sales User")
		return user.name

	def test_a_desk_user_runs_none_of_them(self):
		frappe.set_user(self.make_reader())

		with patch("frappe.enqueue") as enqueue:
			for action in ACTIONS:
				with self.subTest(action), self.assertRaises(frappe.PermissionError):
					getattr(self.settings, action)()
			with self.assertRaises(frappe.PermissionError):
				self.settings.enqueue_publish_all_variants("Colour")

		enqueue.assert_not_called()

	def test_demo_data_stays_out_of_a_company_that_keeps_real_accounts(self):  # role-check: ok set-up entry
		entry = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": get_company(),
				"posting_date": today(),
				"accounts": [
					{"account": get_account("Asset", "Cash"), "debit_in_account_currency": 10},
					{
						"account": get_account("Liability", "Tax") or get_account("Income"),
						"credit_in_account_currency": 10,
						"cost_center": frappe.db.get_value(
							"Cost Center", {"company": get_company(), "is_group": 0}
						),
					},
				],
			}
		)
		entry.insert()
		entry.submit()

		with (
			patch("frappe.enqueue") as enqueue,
			patch("commera.api.admin.settings.has_real_orders", return_value=False),
			patch("commera.api.admin.settings.has_seeded_orders", return_value=False, create=True),
			self.assertRaises(frappe.ValidationError),
		):
			self.settings.install_demo_data()

		enqueue.assert_not_called()
