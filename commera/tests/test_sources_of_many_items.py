# //// Neoffice — added file (no upstream equivalent)
"""A list of many sizes asks the engine for the items a source may exist for, not for every item: nine
queries per item made the "In stock" filter of a 6 000-product shop take a minute."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.webshop_catalog import sources, stock

SUPPLIER_ROW = frappe._dict(warehouse="", auto_enable_if_stock=1, stock_basis="Warehouse Bin")


class SettingsEngine:
	"""An engine that tells its settings, and counts the items it is asked the sources of."""

	def __init__(self, rows):
		self.rows = rows
		self.asked = []

	def get_settings(self):
		return frappe._dict()

	def get_source_rows(self, settings):
		return self.rows

	def get_item_warehouse_sources(self, item_code):
		self.asked.append(item_code)
		return []


class TestSourcesOfManyItems(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.store = frappe.get_cached_doc("Commera Settings").ecommerce_warehouse
		cls.supplier = (
			frappe.get_doc(
				{
					"doctype": "Warehouse",
					"warehouse_name": f"ZZ Source {frappe.generate_hash(length=6)}",
					"company": frappe.db.get_value("Warehouse", cls.store, "company"),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.website_items = {}
		self.engine = SettingsEngine([frappe._dict({**SUPPLIER_ROW, "warehouse": self.supplier})])
		for target, replacement in (
			(sources, {"get_engine": lambda: self.engine}),
			(sources, {"get_website_items": lambda codes: self.website_items}),
		):
			patcher = patch.multiple(target, **replacement)
			patcher.start()
			self.addCleanup(patcher.stop)

	def make_item(self, label, template=None, held_by=None, at_the_shop=3):
		code = f"ZZ-MANY-{label}-{frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": code,
				"item_name": f"ZZ {label}",
				"item_group": frappe.get_all("Item Group", {"is_group": 0}, pluck="name", limit=1)[0],
				"stock_uom": "Nos",
				"is_stock_item": 1,
			}
		).insert(ignore_permissions=True)
		if template:
			frappe.db.set_value("Item", code, "variant_of", template)
		frappe.get_doc(
			{"doctype": "Bin", "item_code": code, "warehouse": self.store, "actual_qty": at_the_shop}
		).insert(ignore_permissions=True)
		if held_by:
			frappe.get_doc(
				{"doctype": "Bin", "item_code": code, "warehouse": held_by, "actual_qty": 5}
			).insert(ignore_permissions=True)
		return code

	def test_an_item_the_shop_warehouse_alone_holds_is_left_out(self):
		plain = self.make_item("PLAIN")

		self.assertEqual(sources.get_items_with_sources([plain]), set())

	def test_a_supplier_that_holds_the_item_brings_it_in(self):
		plain, supplied = self.make_item("PLAIN"), self.make_item("SUPPLIED", held_by=self.supplier)

		self.assertEqual(sources.get_items_with_sources([plain, supplied]), {supplied})

	def test_the_warehouse_of_a_website_item_or_its_templates_brings_the_item_in(self):
		own, template = self.make_item("OWN"), self.make_item("TEMPLATE")
		variant = self.make_item("VARIANT", template=template)
		plain = self.make_item("PLAIN")
		self.website_items = {own: {"has_warehouse": True, "custom": False}}
		self.website_items[template] = {"has_warehouse": False, "custom": True}

		self.assertEqual(sources.get_items_with_sources([own, variant, plain]), {own, variant})

	def test_a_field_read_on_each_item_asks_every_item(self):
		plain = self.make_item("PLAIN")
		self.engine.rows = [
			frappe._dict({**SUPPLIER_ROW, "warehouse": self.supplier, "stock_basis": "Item Field"})
		]

		self.assertEqual(sources.get_items_with_sources([plain]), {plain})

	def test_an_engine_that_does_not_tell_its_settings_is_asked_for_every_item(self):
		plain = self.make_item("PLAIN")
		bare = type("Bare", (), {"get_item_warehouse_sources": lambda self, code: []})()

		with patch.object(sources, "get_engine", lambda: bare):
			self.assertEqual(sources.get_items_with_sources([plain]), {plain})

	def test_the_engine_is_asked_only_for_the_items_that_may_have_a_source(self):
		plain, supplied = self.make_item("PLAIN"), self.make_item("SUPPLIED", held_by=self.supplier)
		stocks = {code: {"stock_qty": 3, "in_stock": 1, "unlimited": 0} for code in (plain, supplied)}

		stock.count_every_source(stocks)

		self.assertEqual(self.engine.asked, [supplied])
		self.assertEqual(stocks[plain], {"stock_qty": 3, "in_stock": 1, "unlimited": 0})
