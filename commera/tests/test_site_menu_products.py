# //// Neoffice — added file (no upstream equivalent): the product entries of the site's menus, once the shop is Commera.
import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import old_addresses
from commera.patches import convert_the_product_entries_of_the_site_menus as menu_patch
from commera.tests import make_test_configurator
from commera.webshop_catalog import migration


@unittest.skipUnless(
	frappe.db.exists("DocType", "Site Menu") and frappe.db.exists("DocType", "Website Item"),
	"the site has no site menus or no webshop",
)
class TestTheProductEntriesOfTheSiteMenus(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		self.group = frappe.db.get_value("Item Group", {"is_group": 0})
		self.configurator = make_test_configurator(self.group)
		self.template = frappe.db.get_value(
			"Style Attribute Configurator", self.configurator, "item_template"
		)

	def make_website_item(self, item_code):
		"""A row of the old shop's table as it was saved: no validation of a real Website Item in the way."""
		doc = frappe.get_doc(
			{"doctype": "Website Item", "item_code": item_code, "web_item_name": item_code, "published": 1}
		)
		doc.name = f"ZZ-WEB-{frappe.generate_hash(length=8)}"
		doc.db_insert()
		return doc.name

	def make_entry(self, value, link_type="product"):
		doc = frappe.get_doc(
			{
				"doctype": "Site Menu",
				"title": "ZZ entry",
				"link_type": link_type,
				"link_value": value,
				"enabled": 1,
			}
		)
		doc.name = f"zz-entry-{frappe.generate_hash(length=8)}"
		doc.db_insert()
		return doc.name

	def value_of(self, entry):
		return frappe.db.get_value("Site Menu", entry, "link_value")

	def test_an_entry_that_names_a_website_item_names_its_product_page(self):
		entry = self.make_entry(self.make_website_item(self.template))
		journal = {}

		self.assertEqual(migration.convert_menu_products(journal), 1)

		self.assertEqual(self.value_of(entry), self.configurator)

	def test_the_entry_of_a_variant_names_the_page_of_the_product_it_hangs_from(self):
		variant = frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": f"ZZ-VAR-{frappe.generate_hash(length=6)}",
				"item_group": self.group,
				"stock_uom": "Nos",
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Item", variant.name, "variant_of", self.template)
		entry = self.make_entry(self.make_website_item(variant.name))

		migration.convert_menu_products({})

		self.assertEqual(self.value_of(entry), self.configurator)

	def test_an_entry_already_on_a_product_page_other_kinds_and_unknown_items_are_left(self):
		on_page = self.make_entry(self.configurator)
		unknown = self.make_entry("ZZ-NO-SUCH-WEBSITE-ITEM")
		category = self.make_entry(self.make_website_item(self.template), link_type="category")
		before = {entry: self.value_of(entry) for entry in (on_page, unknown, category)}

		self.assertEqual(migration.convert_menu_products({}), 0)

		self.assertEqual({entry: self.value_of(entry) for entry in before}, before)

	def test_a_second_run_changes_nothing(self):
		self.make_entry(self.make_website_item(self.template))
		migration.convert_menu_products({})

		self.assertEqual(migration.convert_menu_products({}), 0)

	def test_the_journal_brings_the_old_value_back(self):
		website_item = self.make_website_item(self.template)
		entry = self.make_entry(website_item)
		journal = {}
		migration.convert_menu_products(journal)

		migration.undo_pages(journal)

		self.assertEqual(self.value_of(entry), website_item)

	def test_the_categories_step_converts_them_and_says_how_many(self):
		self.make_entry(self.make_website_item(self.template))

		with patch.object(migration, "get_shop_item_groups", return_value=[]):
			report = migration.run_categories({}, [], {})

		self.assertEqual(report["menu_products"], 1)

	def test_the_patch_converts_a_switched_shop_and_leaves_one_never_switched(self):
		frappe.db.delete(old_addresses.DOCTYPE)
		website_item = self.make_website_item(self.template)
		entry = self.make_entry(website_item)

		menu_patch.execute()
		self.assertEqual(self.value_of(entry), website_item, "no address recorded: the shop never switched")

		old_addresses.remember(old_addresses.OLD_LISTING, "/products")
		menu_patch.execute()
		self.assertEqual(self.value_of(entry), self.configurator)
