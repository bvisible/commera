# //// Neoffice — added file (no upstream equivalent)

# The custom fields of the webshop migration parts exist only on a site that has switched the part on.

import frappe
from frappe.tests import IntegrationTestCase

from commera.tests.webshop_catalog_support import keys_on
from commera.webshop_catalog.fields import (
	FIELDS,
	get_fields,
	install_active_fields,
	install_fields,
	remove_fields,
)
from commera.webshop_catalog.keys import KEYS


def has_custom_field(doctype, fieldname):
	return bool(frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname}))


class TestWebshopCatalogFields(IntegrationTestCase):
	def setUp(self):
		remove_fields("backorder")

	def tearDown(self):
		install_fields("backorder")

	def test_a_site_with_no_key_on_gets_no_field(self):
		install_active_fields()

		self.assertFalse(has_custom_field("Item", "custom_on_backorder"))
		self.assertFalse(has_custom_field("Commera Settings", "custom_allow_items_not_in_stock"))

	def test_a_part_switched_on_gets_its_fields_on_migrate(self):
		with keys_on("backorder"):
			install_active_fields()

		self.assertTrue(has_custom_field("Item", "custom_on_backorder"))
		self.assertTrue(has_custom_field("Commera Settings", "custom_allow_items_not_in_stock"))

	def test_installing_twice_changes_nothing(self):
		install_fields("backorder")
		install_fields("backorder")

		self.assertEqual(
			frappe.db.count("Custom Field", {"dt": "Item", "fieldname": "custom_on_backorder"}), 1
		)

	def test_removing_a_part_takes_its_fields_away(self):
		install_fields("backorder")
		remove_fields("backorder")

		self.assertFalse(has_custom_field("Item", "custom_on_backorder"))

	def test_every_part_with_fields_is_a_known_key(self):
		self.assertLessEqual(set(FIELDS), set(KEYS))

	def test_an_unknown_part_is_refused(self):
		with self.assertRaises(KeyError):
			get_fields("not_a_part")
