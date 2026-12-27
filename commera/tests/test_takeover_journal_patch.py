# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over while the journal was a field of its settings keeps it whole, in a record of its own."""

import frappe

from commera.patches import give_the_takeover_journal_its_own_record as patch_module
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import migration
from commera.webshop_catalog.fields import MODULE
from commera.webshop_catalog.item_fields import create_custom_fields

SETTINGS, FORMER_FIELD = patch_module.SETTINGS, patch_module.FORMER_FIELD


class TestTheTakeoverJournalLeavesTheSettings(MigrationCase):
	def setUp(self):
		super().setUp()
		# A site taken over before the patch may hold a journal of its own in either place.
		frappe.db.delete(migration.JOURNAL)
		frappe.db.delete("Singles", {"doctype": SETTINGS, "field": FORMER_FIELD})
		create_custom_fields(
			{
				SETTINGS: [
					{
						"fieldname": FORMER_FIELD,
						"fieldtype": "Long Text",
						"label": "Webshop Migration Journal",
						"insert_after": "ecommerce_warehouse",
						"hidden": 1,
						"read_only": 1,
						"module": MODULE,
					}
				]
			}
		)

	def write_former(self, journal):
		frappe.db.set_single_value(SETTINGS, FORMER_FIELD, frappe.as_json(journal))

	def assert_the_former_place_is_gone(self):
		self.assertNotIn(FORMER_FIELD, frappe.db.get_singles_dict(SETTINGS))
		self.assertFalse(frappe.get_meta(SETTINGS).has_field(FORMER_FIELD))

	def test_the_takeover_of_before_is_still_undone(self):
		self.publish(self.plain)
		migration.run_steps(["products", "publication"], codes=[self.plain])
		journal = migration.get_journal()
		[page] = self.get_pages(self.plain)
		frappe.db.delete(migration.JOURNAL)
		self.write_former(journal)

		patch_module.execute()

		self.assertEqual(migration.get_journal(), journal)
		self.assert_the_former_place_is_gone()
		migration.rollback(["products", "publication"])
		self.assertFalse(frappe.db.exists(migration.PAGE, page.name))

	def test_a_second_run_keeps_what_was_noted_since(self):
		self.write_former({"settings": {}})
		patch_module.execute()
		journal = {"settings": {}, "publication": ["ZZ-PAGE"]}
		migration.save_journal(journal)

		patch_module.execute()

		self.assertEqual(migration.get_journal(), journal)

	def test_a_shop_never_taken_over_starts_without_a_journal(self):
		patch_module.execute()

		self.assertFalse(frappe.db.count(migration.JOURNAL))
		self.assertEqual(migration.get_journal(), {})
		self.assert_the_former_place_is_gone()

	def test_nothing_is_thrown_away_where_two_journals_differ(self):
		self.write_former({"publication": ["ZZ-FORMER"]})
		migration.save_journal({"publication": ["ZZ-NEW"]})

		patch_module.execute()

		self.assertEqual(migration.get_journal(), {"publication": ["ZZ-NEW"]})
		former = frappe.parse_json(frappe.db.get_singles_dict(SETTINGS)[FORMER_FIELD])
		self.assertEqual(former, {"publication": ["ZZ-FORMER"]})
