# //// Neoffice — added file (no upstream equivalent)
"""The several-stocks engine lives in Commera; webshop's old module paths are the same modules (R14, pas 5).

What breaks if this is wrong: a hook string, a desk method path or an import that still names
`webshop.webshop.multi_warehouse.*` lands on a copy that no longer matches the one Commera reads."""

import ast
import importlib
import importlib.util
import pathlib
import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import doctype_owner
from commera.multi_warehouse import procurement
from commera.multi_warehouse import sources as engine
from commera.tests.test_old_shop_promises import get_company, make_item, make_warehouse, put_in_stock
from commera.webshop_catalog import sources as door
from commera.webshop_catalog import stock

MODULES = ("delays", "sources", "procurement")
WEBSHOP_IS_HERE = importlib.util.find_spec("webshop") is not None


def get_module_names(name: str) -> tuple[str, str]:
	return f"commera.multi_warehouse.{name}", f"webshop.webshop.multi_warehouse.{name}"


class TestTheEngineIsOneCopy(unittest.TestCase):
	@unittest.skipUnless(WEBSHOP_IS_HERE, "webshop is not in this bench")
	def test_the_old_module_paths_are_the_same_modules(self):
		for name in MODULES:
			new, old = get_module_names(name)
			self.assertIs(importlib.import_module(old), importlib.import_module(new), name)

	@unittest.skipUnless(WEBSHOP_IS_HERE, "webshop is not in this bench")
	def test_importing_a_name_from_the_old_path_gives_the_new_function(self):
		from webshop.webshop.multi_warehouse import sources as old_sources
		from webshop.webshop.multi_warehouse.procurement import process_sales_order
		from webshop.webshop.multi_warehouse.sources import is_enabled

		self.assertIs(old_sources, engine)
		self.assertIs(is_enabled, engine.is_enabled)
		self.assertIs(process_sales_order, procurement.process_sales_order)

	@unittest.skipUnless(WEBSHOP_IS_HERE, "webshop is not in this bench")
	def test_a_patch_on_the_old_path_reaches_the_engine(self):
		with patch("webshop.webshop.multi_warehouse.sources.get_settings", return_value="asked"):
			self.assertEqual(engine.get_settings(), "asked")

	@unittest.skipUnless(WEBSHOP_IS_HERE, "webshop is not in this bench")
	def test_every_hook_string_of_webshop_that_names_the_engine_resolves_to_it(self):
		from webshop import hooks

		paths = sorted({path for path in get_hook_paths(hooks.doc_events) if ".multi_warehouse." in path})
		self.assertTrue(paths, "webshop no longer hooks the engine: this test has nothing to guard")
		for path in paths:
			module_name, function_name = path.rsplit(".", 1)
			function = getattr(importlib.import_module(module_name), function_name)
			self.assertTrue(callable(function), path)
			self.assertEqual(function.__module__.split(".")[:2], ["commera", "multi_warehouse"], path)

	@unittest.skipUnless(WEBSHOP_IS_HERE, "webshop is not in this bench")
	def test_the_desk_actions_the_product_list_calls_answer_where_commera_sleeps(self):
		from webshop.webshop.doctype.website_item import website_item

		with patch.dict(frappe.local.conf, {"commera_active": 0}):
			for name in ("get_configured_sources", "bulk_set_item_source"):
				self.assertIn(getattr(website_item, name), frappe.whitelisted, name)


class TestTheEngineNeedsWebshopOnlyWhereItSays(unittest.TestCase):
	def test_no_module_of_the_engine_imports_webshop_when_it_loads(self):
		for name in MODULES:
			tree = ast.parse(get_source(name))
			top_level = [node for node in tree.body if isinstance(node, ast.Import | ast.ImportFrom)]
			named = [get_imported_module(node) for node in top_level]
			self.assertEqual([module for module in named if module.split(".")[0] == "webshop"], [], name)

	def test_nothing_of_the_engine_calls_webshop(self):
		found = set()
		for name in MODULES:
			for function in ast.walk(ast.parse(get_source(name))):
				if not isinstance(function, ast.FunctionDef):
					continue
				for node in ast.walk(function):
					if isinstance(node, ast.Import | ast.ImportFrom) and get_imported_module(node).startswith(
						"webshop"
					):
						found.add(function.name)
		self.assertEqual(found, set())

	def test_one_function_holds_the_stock_count_of_a_warehouse(self):
		with patch.object(engine, "get_bin_quantity", return_value=4.0) as counted:
			self.assertEqual(engine.get_source_qty("ITEM", frappe._dict(warehouse="Store - X")), 4.0)
		counted.assert_called_once_with("ITEM", "Store - X")

	def test_a_field_source_never_asks_the_stock_count(self):
		with patch.object(engine, "get_bin_quantity") as counted:
			engine.get_source_qty(
				"ITEM", frappe._dict(stock_basis="Item Field", stock_field=None, warehouse="W")
			)
		counted.assert_not_called()


class TestWhatAWarehouseCanStillSell(IntegrationTestCase):
	def setUp(self):
		self.item, self.store = make_item(), make_warehouse("ZZ Engine Store")
		self.addCleanup(frappe.db.rollback)

	def reserve(self, warehouse: str, qty: float):
		frappe.db.set_value("Bin", {"item_code": self.item, "warehouse": warehouse}, "reserved_qty", qty)

	def test_what_orders_the_till_and_expired_batches_hold_is_not_sold_again(self):
		put_in_stock(self.item, self.store, 10)
		self.reserve(self.store, 2)
		till = "erpnext.accounts.doctype.pos_invoice.pos_invoice.get_pos_reserved_qty"
		with (
			patch(till, return_value=1),
			patch.object(stock, "get_expired_batch_qtys", return_value={self.item: 3}),
			patch.object(stock, "get_held_for_other_lines", return_value={self.item: 1}),
		):
			self.assertEqual(engine.get_bin_quantity(self.item, self.store), 3)

	def test_a_group_is_the_sum_of_its_warehouses_and_one_in_debt_takes_nothing_from_the_others(self):
		group = frappe.get_doc(
			{
				"doctype": "Warehouse",
				"warehouse_name": "ZZ Engine Group",
				"company": get_company(),
				"is_group": 1,
			}
		).insert(ignore_permissions=True)
		for label, held, reserved in (("ZZ Engine A", 4, 0), ("ZZ Engine B", 2, 5)):
			leaf = make_warehouse(label)
			moved = frappe.get_doc("Warehouse", leaf)
			moved.parent_warehouse = group.name
			moved.save(ignore_permissions=True)
			put_in_stock(self.item, leaf, held)
			self.reserve(leaf, reserved)
		self.assertEqual(engine.get_bin_quantity(self.item, group.name), 4)

	def test_the_quantity_is_said_in_the_sales_unit(self):
		put_in_stock(self.item, self.store, 24)
		with patch.object(stock, "get_sales_unit_factors", return_value={self.item: 12}):
			self.assertEqual(engine.get_bin_quantity(self.item, self.store), 2)

	def test_an_item_without_stock_or_without_warehouse_counts_nothing(self):
		self.assertEqual(engine.get_bin_quantity(make_item(is_stock_item=0), self.store), 0)
		self.assertEqual(engine.get_bin_quantity(self.item, None), 0)


class TestTheDoorToTheEngine(unittest.TestCase):
	def setUp(self):
		frappe.local.flags.pop("commera_engine_settings", None)
		self.addCleanup(frappe.local.flags.pop, "commera_engine_settings", None)

	def test_without_its_settings_type_there_is_no_engine_and_nothing_is_asked_of_it(self):
		with (
			patch.object(doctype_owner, "is_doctype_loadable", return_value=False),
			patch.object(engine, "is_enabled") as asked,
		):
			self.assertIsNone(door.get_engine())
		asked.assert_not_called()

	def test_with_the_settings_type_and_the_feature_on_the_door_gives_the_engine(self):
		with (
			patch.object(doctype_owner, "is_doctype_loadable", return_value=True),
			patch.object(engine, "is_enabled", return_value=True),
		):
			self.assertIs(door.get_engine(), engine)

	def test_with_the_feature_off_there_is_no_engine(self):
		with (
			patch.object(doctype_owner, "is_doctype_loadable", return_value=True),
			patch.object(engine, "is_enabled", return_value=False),
		):
			self.assertIsNone(door.get_engine())

	def test_the_type_is_looked_up_once_per_request(self):
		with (
			patch.object(doctype_owner, "is_doctype_loadable", return_value=True) as loadable,
			patch.object(engine, "is_enabled", return_value=False),
		):
			door.get_engine()
			door.get_engine()
		loadable.assert_called_once_with("Webshop Settings")

	def test_the_door_does_not_ask_whether_webshop_is_installed(self):
		with (
			patch.object(doctype_owner, "is_doctype_loadable", return_value=True),
			patch.object(engine, "is_enabled", return_value=True),
			patch("frappe.get_installed_apps", return_value=["frappe", "commera"]),
		):
			self.assertIs(door.get_engine(), engine)


def get_hook_paths(value):
	"""Every dotted string a hooks dict holds, however deep."""
	if isinstance(value, str):
		yield value
	elif isinstance(value, dict):
		for inner in value.values():
			yield from get_hook_paths(inner)
	elif isinstance(value, list | tuple):
		for inner in value:
			yield from get_hook_paths(inner)


def get_source(name: str) -> str:
	return pathlib.Path(importlib.import_module(f"commera.multi_warehouse.{name}").__file__).read_text()


def get_imported_module(node) -> str:
	if isinstance(node, ast.ImportFrom):
		return node.module or ""
	return node.names[0].name
