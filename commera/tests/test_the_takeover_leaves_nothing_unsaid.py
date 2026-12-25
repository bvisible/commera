# //// Neoffice — added file (no upstream equivalent): what a real takeover left wrong without a word (2026-12-25).

import os
import subprocess
import sys

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.nestedset import get_root_of, rebuild_tree

from commera.api.admin.home import get_home, has_shipping
from commera.category_tree import get_choices
from commera.data.product_taxonomy import CATEGORY_PREFIX
from commera.sdk.shop import get_shop
from commera.seo import get_store_name as get_title_name
from commera.shop_name import get_unnamed_shop_name
from commera.storefront_access import get_store_name
from commera.webshop_catalog.category_repair import repair_item_groups

SETTINGS = "Commera Settings"


class TestWhatTheTakeoverLeaves(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.savepoint("takeover_leaves")
		self.addCleanup(self.put_back)

	def put_back(self):
		frappe.db.rollback(save_point="takeover_leaves")
		for doctype in (SETTINGS, "Website Settings"):
			frappe.clear_document_cache(doctype, doctype)

	def set_single(self, doctype, field, value):
		frappe.db.set_single_value(doctype, field, value)
		frappe.clear_document_cache(doctype, doctype)

	def test_a_shop_without_a_name_is_called_by_its_site_then_by_its_company(self):
		self.set_single(SETTINGS, "store_name", "")
		company = frappe.db.get_single_value(SETTINGS, "company")
		self.assertTrue(company)
		for app_name, expected in (("Neoffice", company), ("", company), ("Maison ZZ", "Maison ZZ")):
			self.set_single("Website Settings", "app_name", app_name)
			self.assertEqual(get_shop()["name"], expected)
			self.assertEqual(
				(get_unnamed_shop_name(), get_title_name(), get_store_name()), (expected,) * 3, app_name
			)

	def test_an_option_priced_by_a_rule_of_the_erp_counts_as_a_delivery_that_is_set(self):
		frappe.db.set_value("Shipping Service", {"enabled": 1}, "enabled", 0)
		self.assertFalse(has_shipping(frappe.get_single(SETTINGS)))
		company = frappe.db.get_single_value(SETTINGS, "company")
		account = frappe.db.get_value("Account", {"company": company, "is_group": 0, "root_type": "Income"})
		rule = frappe.get_doc(
			{
				"doctype": "Shipping Rule",
				"label": "ZZ takeover rule",
				"shipping_rule_type": "Selling",
				"calculate_based_on": "Fixed",
				"shipping_amount": 7,
				"company": company,
				"account": account,
				"cost_center": frappe.get_cached_value("Company", company, "cost_center"),
			}
		)
		rule.db_insert()
		service = {"doctype": "Shipping Service", "name": "ZZ takeover", "title": "ZZ takeover", "enabled": 1}
		frappe.get_doc({**service, "provider": "Offline", "custom_shipping_rule": rule.name}).db_insert()

		self.assertTrue(has_shipping(frappe.get_single(SETTINGS)))
		frappe.db.set_value("Shipping Rule", rule.name, "disabled", 1)
		self.assertFalse(has_shipping(frappe.get_single(SETTINGS)))

	def test_each_module_that_reads_the_name_loads_first(self):
		env = {**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)}
		for module in ("commera.storefront_access", "commera.utils", "commera.shop_name", "commera.seo"):
			run = subprocess.run(
				[sys.executable, "-c", f"import {module}"], env=env, capture_output=True, text=True
			)
			self.assertEqual(run.returncode, 0, f"{module}: {run.stderr[-600:]}")

	def test_home_names_the_ways_to_pay_left_to_complete(self):
		self.assertIsInstance(get_home()["old_payments"], list)

	def test_a_damaged_tree_still_shows_the_merchants_categories_and_the_takeover_repairs_it(self):
		root = frappe.db.get_value("Item Group", {"parent_item_group": ["is", "not set"]})
		group = frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": "ZZ Vases", "parent_item_group": root, "is_group": 1}
		).insert()
		self.addCleanup(rebuild_tree, "Item Group")
		repair_item_groups()  # the site may come with a damaged tree of its own
		self.assertFalse(repair_item_groups())
		past = frappe.db.get_value("Item Group", root, "rgt")
		frappe.db.set_value("Item Group", group.name, {"lft": past + 1, "rgt": past + 2})

		shown = [choice["value"] for choice in get_choices()["choices"]]
		self.assertNotIn(root, shown)
		shelves = [value.startswith(CATEGORY_PREFIX) for value in shown]
		self.assertFalse(shelves[shown.index("ZZ Vases")])
		self.assertEqual(shelves, sorted(shelves))

		frappe.db.set_value("Item Group", group.name, "parent_item_group", None)
		self.assertIn("ZZ Vases", [choice["value"] for choice in get_choices()["choices"]])
		self.assertFalse(
			repair_item_groups()
		)  # two groups without a parent: which is the root is not guessed
		frappe.db.set_value("Item Group", group.name, "parent_item_group", root)

		self.assertTrue(repair_item_groups())
		self.assertEqual(get_root_of("Item Group"), root)
		self.assertFalse(repair_item_groups())
