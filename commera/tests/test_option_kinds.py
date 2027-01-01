# //// Neoffice — added file (no upstream equivalent): what an attribute is in the shop (a colour, a size) is said
# //// on the attribute itself, in the shop's language or not: no name decides it.

import frappe

from commera.api.admin.catalog import (
	add_attribute_value,
	get_attributes,
	get_option_suggestions,
	set_attribute_kind,
)
from commera.api.admin.imports import get_product_options
from commera.catalog.option_rules import ensure_attribute_exists

# //// Neoffice — these two moved out of api/admin/catalog.py in the upstream split (#865).
from commera.catalog.options import get_template_attributes
from commera.catalog.product_taxonomy import get_category_options, get_taxonomy
from commera.discovery import product_schema
from commera.option_kinds import FIELD, designate_default_attributes, get_shop_attribute
from commera.tests.test_admin_product_like_erp import ProductLikeErpTestCase


class OptionKindCase(ProductLikeErpTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		# A site may have designated its own: each test says what it needs.
		frappe.db.set_value("Item Attribute", {"name": ["is", "set"]}, FIELD, "")
		tag = frappe.generate_hash(length=5)
		self.colour, self.size = f"Teinte {tag}", f"Pointure {tag}"
		ensure_attribute_exists(self.colour, f"Grenat {tag}", f"G{tag}")
		ensure_attribute_exists(self.size, f"Quarante {tag}", f"Q{tag}")
		self.as_merchant()

	def row(self, attribute) -> dict:
		return {row["name"]: row for row in get_attributes()}[attribute]


class TestAnAttributeSaysWhatItIs(OptionKindCase):
	def test_a_name_says_nothing(self):
		ensure_attribute_exists("Couleur", "Rouge", "ROU")

		self.assertFalse(self.row("Couleur")["is_colour"])
		self.assertEqual(self.row(self.colour)["kind"], "")

	def test_the_designated_colour_and_size_are_read_as_such(self):
		set_attribute_kind(self.colour, "Colour")
		set_attribute_kind(self.size, "Size")

		self.assertTrue(self.row(self.colour)["is_colour"])
		self.assertTrue(self.row(self.size)["is_size"])
		self.assertFalse(self.row(self.size)["is_option"])
		self.assertTrue(product_schema.is_colour_attribute(self.colour))
		self.assertFalse(product_schema.is_colour_attribute(self.size))

	def test_a_value_of_a_designated_colour_gets_its_dot(self):
		set_attribute_kind(self.colour, "Colour")

		values = add_attribute_value(self.colour, "Red")["values"]

		self.assertEqual({row["value"]: row["color"] for row in values}["Red"], "#C81E1E")

	def test_a_product_in_a_designated_size_has_one_page(self):
		set_attribute_kind(self.size, "Size")
		value = self.row(self.size)["values"][0]["value"]

		template = self.add(price=10, options=[{"attribute": self.size, "values": [value]}])

		self.assertEqual(list(self.pages_of(template)), ["Standard"])
		self.assertEqual(get_template_attributes(template), [self.size])

	def test_only_a_colour_or_a_size_can_be_said(self):
		self.assertRaises(frappe.ValidationError, set_attribute_kind, self.colour, "Scent")

	def test_saying_it_takes_the_right_to_write_the_attribute(self):
		frappe.set_user("Guest")

		self.assertRaises(frappe.PermissionError, set_attribute_kind, self.colour, "Colour")


class TestTheShopWritesIntoItsOwnAttributes(OptionKindCase):
	def test_a_csv_import_writes_colour_and_size_into_the_designated_ones(self):
		set_attribute_kind(self.colour, "Colour")
		set_attribute_kind(self.size, "Size")

		options, _combinations = get_product_options([{"color": "Grenat", "size": "42"}])

		self.assertEqual([option["attribute"] for option in options], [self.colour, self.size])

	def test_without_a_designation_the_shop_writes_into_its_own(self):
		self.assertEqual(get_shop_attribute("Colour"), "Color")
		self.assertEqual(get_shop_attribute("Size"), "Size")

	def test_a_suggested_colour_takes_the_shop_s_attribute(self):
		set_attribute_kind(self.colour, "Colour")
		category = next(
			category
			for category in get_taxonomy().categories.values()
			if "Color" in [option["name"] for option in get_category_options(category)]
		)

		names = [option["name"] for option in get_option_suggestions(category.id)]

		self.assertIn(self.colour, names)
		self.assertNotIn("Color", names)


class TestTheErpPresetsAreFilledInOnce(OptionKindCase):
	def test_the_presets_of_a_french_site_and_the_attributes_with_swatches(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value("System Settings", "language", "fr")
		ensure_attribute_exists("Couleur", "Rouge", "ROU")
		ensure_attribute_exists("Taille", "Petit", "PT")
		frappe.get_doc(
			{
				"doctype": "Swatch",
				"attribute": self.colour,
				"attribute_value": self.row(self.colour)["values"][0]["value"],
				"color": "#7A1F2B",
			}
		).insert()
		frappe.db.set_value("Item Attribute", self.size, FIELD, "Size")

		designate_default_attributes()

		wanted = {"Couleur": "Colour", "Taille": "Size", self.colour: "Colour", self.size: "Size"}
		found = {name: frappe.db.get_value("Item Attribute", name, FIELD) for name in wanted}
		self.assertEqual(found, wanted)
