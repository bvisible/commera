# Copyright (c) 2025, company@bwhstudios.com and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from commera.tests.test_order_access import make_website_user

# //// Neoffice — the records of these links walk down to the Payment Gateway doctype, which only the payments app
# //// carries: the CI lane without it died in setUpClass. The tests need no record of any of them.
IGNORE_TEST_RECORD_DEPENDENCIES = [
	"Account",
	"Company",
	"Customer Group",  # //// Neoffice — the group of a new customer, a setting of ours (webshop_catalog/fields.py)
	"Email Template",
	"Footer Section Config",
	"Item Attribute",
	"Item Group",
	"Item Tax Template",
	"OAuth Client",
	"Price List",
	"Print Format",
	"Sales Taxes and Charges Template",
	"Shipping Rule",
	"Warehouse",
]


class TestCommeraSettings(IntegrationTestCase):
	def test_a_shopper_cannot_run_the_settings_actions(self):
		"""run_doc_method checks only read, which every logged-in user holds on this Single."""
		settings = frappe.get_doc("Commera Settings")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(make_website_user())

		actions = {
			"publish_all_items": settings.publish_all_items,
			"install_demo_data": settings.install_demo_data,
			"sync_item_group_mapping_to_ecommerce_items": settings.sync_item_group_mapping_to_ecommerce_items,
			"enqueue_publish_all_variants": lambda: settings.enqueue_publish_all_variants("Colour"),
		}
		for name, action in actions.items():
			with self.subTest(action=name), self.assertRaises(frappe.PermissionError):
				action()
