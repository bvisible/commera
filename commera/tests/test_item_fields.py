# //// Neoffice — added file (no upstream equivalent)

# The Item is the ERP's: Commera puts no field on it, neither ours nor upstream's. What the shop says of a product is on
# its Website Item (webshop_catalog/shop_sheet.py).

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.setup import customizations
from commera.webshop_catalog import fields as catalog_fields
from commera.webshop_catalog import item_fields
from commera.webshop_catalog.item_fields import leave_item_alone

APP = Path(frappe.get_app_path("commera"))
# What upstream declares for the Item, and the filter leaves out. Never add a name to make this pass: give the new field a
# place on the Website Item first, then read and write it there.
LEFT_OUT = {
	"custom_ecommerce_tab",
	"custom_ecommerce_variant_grid",
	"custom_collections",
	"custom_is_sample_product",
	"custom_package_length",
	"custom_package_width",
	"custom_package_height",
	# Upstream's gift cards, off here: ours are Coupon Codes, and their item is named in the settings (commera_loyalty/).
	"commera_is_gift_card",
	"commera_gift_card_expiry_days",
	"commera_gift_card_template_suffix",
}
WHERE_IT_GOES = (
	"The Item is the ERP's. What the shop says of a product goes on its Website Item: declare the field for « Website "
	"Item » in webshop_catalog/fields.py, and read and write it through webshop_catalog/shop_sheet.py."
)
MAKERS = ("create_custom_field", "create_custom_fields")
# The one file that calls Frappe's own, through the filter: a file that takes `create_custom_fields` from it is filtered.
THE_FILTER = "webshop_catalog/item_fields.py"
# The direct writes of the Item that `WRITTEN` does not name, and why each is let through.
LET_THROUGH = {
	(
		"api/admin/sample_products.py",
		"description",
	): "a site without the type Website Item has no other place",
	("importers/webshop.py", "description"): "upstream's set_item_descriptions, which nothing calls here",
}
# A dict in one of these calls is a filter: it reads the fields of the Item, or takes them away.
READERS = ("exists", "get_value", "get_all", "count", "delete")


def get_names(custom_fields: dict) -> set[str]:
	"""The fields a declaration gives the Item."""
	return {
		field["fieldname"]
		for doctypes, fields in custom_fields.items()
		for field in fields
		if "Item" in ((doctypes,) if isinstance(doctypes, str) else doctypes)
	}


def get_declared() -> set[str]:
	return set().union(*(get_names(module.CUSTOM_FIELDS) for module in customizations.MODULES))


def read_sources():
	for path in sorted(APP.rglob("*.py")):
		if "tests" not in path.parts and not path.name.startswith("test_"):
			yield path, ast.parse(path.read_text())


def says_item(node) -> bool:
	return isinstance(node, ast.Constant) and node.value == "Item"


def get_name(call: ast.Call) -> str:
	return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "")


def is_filtered(tree) -> bool:
	return any(
		isinstance(node, ast.ImportFrom)
		and node.module == "commera.webshop_catalog.item_fields"
		and any(name.name == "create_custom_fields" and not name.asname for name in node.names)
		for node in ast.walk(tree)
	)


def get_makers(tree) -> list:
	"""Every place that may put a field on the Item. The filter's own `create_custom_fields` never does."""
	filters = {
		id(part)
		for node in ast.walk(tree)
		if isinstance(node, ast.Call) and get_name(node) in READERS
		for part in ast.walk(node)
	}
	safe = is_filtered(tree)
	return [
		node
		for node in ast.walk(tree)
		if id(node) not in filters
		and makes_an_item_field(node)
		and not (safe and isinstance(node, ast.Call) and get_name(node) == "create_custom_fields")
	]


def makes_an_item_field(node) -> bool:
	"""A field for the Item, or one whose document is not said where it is made."""
	if isinstance(node, ast.Call):
		if get_name(node) not in MAKERS or not node.args:
			return False
		first = node.args[0]
		if isinstance(first, ast.Dict):
			return any(
				says_item(part) for key in first.keys for part in ast.walk(key or ast.Constant("Item"))
			)
		return says_item(first) or not isinstance(first, ast.Constant)
	if isinstance(node, ast.Assign):
		return says_item(node.value) and any(getattr(to, "attr", "") == "dt" for to in node.targets)
	if isinstance(node, ast.Dict):
		said = {
			key.value: value
			for key, value in zip(node.keys, node.values, strict=False)
			if isinstance(key, ast.Constant)
		}
		return says_item(said.get("dt")) and "fieldname" in said
	return False


def get_constants(tree) -> dict[str, str]:
	"""The words a file gives a name to, at its top."""
	return {
		target.id: node.value.value
		for node in tree.body
		if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
		for target in node.targets
		if isinstance(target, ast.Name)
	}


def get_written(tree) -> list[tuple[str, int]]:
	"""(field, line) of each direct write of the Item; « ? » when the line does not say the field."""
	words = get_constants(tree)

	def read(node):
		return node.value if isinstance(node, ast.Constant) else words.get(getattr(node, "id", None), "?")

	found = []
	for node in ast.walk(tree):
		if not (isinstance(node, ast.Call) and get_name(node) == "set_value" and len(node.args) > 2):
			continue
		if read(node.args[0]) != "Item":
			continue
		fields = node.args[2].keys if isinstance(node.args[2], ast.Dict) else [node.args[2]]
		found += [(read(field), node.lineno) for field in fields]
	return found


class TestNothingIsDeclaredForTheItem(IntegrationTestCase):
	def test_upstream_declares_no_field_we_do_not_know(self):
		new = get_declared() - LEFT_OUT
		self.assertFalse(new, f"New on the Item: {', '.join(sorted(new))}. {WHERE_IT_GOES}")

	def test_no_part_of_ours_declares_one(self):
		names = get_names(catalog_fields.get_fields())
		self.assertFalse(names, f"On the Item: {', '.join(sorted(names))}. {WHERE_IT_GOES}")

	def test_no_code_makes_one_on_its_own(self):
		found = [
			f"{path.relative_to(APP)}:{node.lineno}"
			for path, tree in read_sources()
			if str(path.relative_to(APP)) != THE_FILTER
			for node in get_makers(tree)
		]
		self.assertFalse(found, f"{', '.join(found)}. {WHERE_IT_GOES}")

	def test_the_reading_above_sees_each_way_to_make_one(self):
		for made in (
			'create_custom_fields({"Item": fields})',
			'create_custom_fields({("Item", "Brand"): fields})',
			'create_custom_field("Item", field)',
			"create_custom_fields(CUSTOM_FIELDS)",
			'field = frappe.new_doc("Custom Field"); field.dt = "Item"',
			'frappe.get_doc({"doctype": "Custom Field", "dt": "Item", "fieldname": "custom_x"}).insert()',
		):
			with self.subTest(made):
				self.assertTrue(get_makers(ast.parse(made)))
		read = 'frappe.db.exists("Custom Field", {"dt": "Item", "fieldname": name})'
		self.assertFalse(get_makers(ast.parse(read)))

	def test_a_file_is_let_through_by_the_filter_alone(self):
		call = "create_custom_fields(module.CUSTOM_FIELDS)"
		ours = f"from commera.webshop_catalog.item_fields import create_custom_fields\n{call}"
		frappes = f"from frappe.custom.doctype.custom_field.custom_field import create_custom_fields\n{call}"
		self.assertFalse(get_makers(ast.parse(ours)))
		self.assertTrue(get_makers(ast.parse(frappes)))
		self.assertTrue(get_makers(ast.parse(f'{ours}\ncreate_custom_field("Item", field)')))

	def test_no_exported_file_holds_one(self):
		found = []
		for path in [*APP.rglob("custom/*.json"), *APP.glob("fixtures/*.json")]:
			held = json.loads(path.read_text())
			rows = held.get("custom_fields", []) if isinstance(held, dict) else held
			if any(row.get("dt") == "Item" and row.get("fieldname") for row in rows):
				found.append(str(path.relative_to(APP)))
		self.assertFalse(found, f"{', '.join(found)}. {WHERE_IT_GOES}")


class TestADirectWriteOfTheItem(IntegrationTestCase):
	"""The gestures of the merchant are played (test_the_item_stays_the_erps.py); this reads the code no gesture reaches."""

	def test_each_names_a_field_of_the_list(self):
		found = [
			f"{path.relative_to(APP)}:{line} {field}"
			for path, tree in read_sources()
			# A patch runs once, on what a site held then.
			if "patches" not in path.parts
			for field, line in get_written(tree)
			if field not in item_fields.WRITTEN and (str(path.relative_to(APP)), field) not in LET_THROUGH
		]
		self.assertFalse(found, f"{', '.join(found)}. {WHERE_IT_GOES}")

	def test_nothing_calls_the_write_upstream_left(self):
		callers = [
			str(path.relative_to(APP))
			for path, tree in read_sources()
			for node in ast.walk(tree)
			if isinstance(node, ast.Call) and get_name(node) == "set_item_descriptions"
		]
		self.assertFalse(callers)

	def test_the_reading_above_sees_each_way_to_write(self):
		for write, fields in (
			('frappe.db.set_value("Item", code, "custom_x", 1)', ["custom_x"]),
			('frappe.db.set_value("Item", code, {"custom_x": 1, "brand": None})', ["custom_x", "brand"]),
			('ITEM = "Item"\nFLAG = "custom_x"\nfrappe.db.set_value(ITEM, code, FLAG, 1)', ["custom_x"]),
			('frappe.db.set_value("Item", code, values)', ["?"]),
			('frappe.db.set_value("Item Group", name, "custom_x", 1)', []),
		):
			with self.subTest(write):
				self.assertEqual([field for field, _line in get_written(ast.parse(write))], fields)


class TestTheFilter(IntegrationTestCase):
	def test_it_leaves_out_the_item_alone(self):
		of_group, shared = [{"fieldname": "a"}], [{"fieldname": "b"}]
		declared = {
			"Item": [{"fieldname": "c"}],
			"Item Group": of_group,
			("Item", "Brand", "Customer"): shared,
		}

		self.assertEqual(leave_item_alone(declared), {"Item Group": of_group, ("Brand", "Customer"): shared})
		self.assertEqual(leave_item_alone({("Item", "Brand"): shared}), {"Brand": shared})

	def test_no_line_fetches_what_the_item_has_not_got(self):
		"""Frappe reads the source of each `fetch_from` at every save: a column that is not there refuses them all."""
		line = {"fieldname": "on_line", "fetch_from": "item_code.on_item"}
		brand = {"fieldname": "brand", "fetch_from": "item_code.brand"}
		declared = {"Sales Order Item": [line, brand], "Item": [{"fieldname": "on_item"}]}

		self.assertEqual(leave_item_alone(declared), {"Sales Order Item": [{"fieldname": "on_line"}, brand]})
		self.assertEqual(line["fetch_from"], "item_code.on_item")

	def test_a_field_upstream_adds_tomorrow_never_reaches_a_site(self):
		tomorrow = SimpleNamespace(
			CUSTOM_FIELDS={
				"Item": [{"fieldname": "custom_new_shop_choice", "fieldtype": "Check"}],
				"Brand": [{"fieldname": "custom_other", "fieldtype": "Check"}],
			},
			PROPERTY_SETTERS=[],
		)
		with (
			patch.object(customizations, "MODULES", (*customizations.MODULES, tomorrow)),
			patch.object(item_fields, "make_custom_fields") as make,
			patch.object(customizations, "create_property_setter"),
		):
			customizations.create_customizations()

		made = [call.args[0] for call in make.call_args_list]
		self.assertIn("Brand", made[-1])
		self.assertEqual(set().union(*map(get_names, made)), set())

	def test_nor_does_one_a_part_of_ours_would_declare(self):
		part = {"Item": [{"fieldname": "custom_mine", "fieldtype": "Check", "insert_after": "brand"}]}
		with (
			patch.dict(catalog_fields.FIELDS, {"a_new_part": part}),
			patch.object(item_fields, "make_custom_fields") as make,
		):
			catalog_fields.install_fields("a_new_part")

		self.assertEqual(set().union(*(get_names(call.args[0]) for call in make.call_args_list)), set())


class TestTheSiteHasNone(IntegrationTestCase):
	"""After the installation and a migrate."""

	def test_no_field_of_commera_is_on_the_item(self):
		customizations.create_customizations()
		catalog_fields.install_active_fields()

		ours = frappe.get_all(
			"DocType", filters={"module": ["in", frappe.get_module_list("commera")]}, pluck="name"
		)
		found = frappe.get_all(
			"Custom Field",
			filters={"dt": "Item"},
			or_filters={
				"module": ["in", frappe.get_module_list("commera")],
				"fieldname": ["in", list(get_declared() | LEFT_OUT)],
				"options": ["in", ours],
			},
			pluck="fieldname",
		)
		self.assertEqual(found, [], WHERE_IT_GOES)
