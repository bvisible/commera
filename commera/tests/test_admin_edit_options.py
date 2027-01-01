# Copyright (c) 2026, company@bwhstudios.com and Contributors

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry

from commera.api.admin.catalog import (
	create_attribute,
	delete_product,
	get_product,
	save_product_options,
)
from commera.catalog.option_rules import (
	DEFAULT_OPTION_ATTRIBUTE,
	SIZE_ATTRIBUTE,
	TITLE_MAX_LENGTH,
	get_variant_title,
)
from commera.tests.shop_sheet_support import use_sheets  # //// Neoffice
from commera.tests.test_admin_add_product import AddProductTestCase


class TestEditOptions(AddProductTestCase):
	# //// Neoffice — on Frappe 15 the Website Item comes with the webshop, which CI does not install: it stands in here.
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		self.shade = create_attribute(f"Edit Shade {self.suffix}", "Black, Blue")["name"]
		self.storage = create_attribute(f"Edit Storage {self.suffix}", "128 GB, 256 GB")["name"]
		self.finish = create_attribute(f"Edit Finish {self.suffix}", "Matte, Gloss")["name"]
		self.title = f"Edit Phone {self.suffix}"
		self.item_template = self.add_product(
			title=self.title,
			options=[{"attribute": self.shade, "values": ["Black", "Blue"]}],
			price=1000,
			sale_price=900,
		)

	def save(self, *options):
		return save_product_options(
			self.item_template,
			options=[{"attribute": attribute, "values": values} for attribute, values in options],
		)

	def get_options(self):
		return [
			(option["attribute"], option["values"]) for option in get_product(self.item_template)["options"]
		]

	def get_listed(self):
		return {
			(variant["option"], size["size"]): size
			for variant in get_product(self.item_template)["variants"]
			for size in variant["sizes"]
		}

	def is_disabled(self, item_code):
		return frappe.db.get_value("Item", item_code, "disabled")

	def test_a_product_grows_from_one_option_to_three(self):
		single_option_codes = [size["item_code"] for size in self.get_listed().values()]

		result = self.save((self.shade, ["Black", "Blue"]), (self.storage, ["128 GB", "256 GB"]))

		self.assertEqual((result["created"], result["disabled"]), (4, 2))
		self.assertEqual(
			self.get_options(), [(self.shade, ["Black", "Blue"]), (self.storage, ["128 GB", "256 GB"])]
		)
		self.assertEqual(
			set(self.get_listed()),
			{(shade, storage) for shade in ("Black", "Blue") for storage in ("128 GB", "256 GB")},
		)
		self.assertTrue(all(self.is_disabled(item_code) for item_code in single_option_codes))
		self.assertEqual(
			{(size["default_rate"], size["sale_rate"]) for size in self.get_listed().values()}, {(1000, 900)}
		)

		self.save(
			(self.shade, ["Black", "Blue"]),
			(self.storage, ["128 GB", "256 GB"]),
			(self.finish, ["Matte", "Gloss"]),
		)

		listed = self.get_listed()
		self.assertEqual(len(listed), 8)
		self.assertIn(("Black", "256 GB / Gloss"), listed)
		self.assertEqual(
			frappe.db.get_value("Item", listed[("Black", "256 GB / Gloss")]["item_code"], "item_name"),
			f"{self.title} - Black - 256 GB / Gloss",
		)
		self.assertTrue(get_product(self.item_template)["can_edit_options"])

	def test_removing_an_option_brings_back_the_variants_without_it(self):
		single_option_codes = {size["item_code"] for size in self.get_listed().values()}
		self.save((self.shade, ["Black", "Blue"]), (self.storage, ["128 GB"]))

		result = self.save((self.shade, ["Black", "Blue"]))

		self.assertEqual((result["created"], result["restored"], result["disabled"]), (0, 2, 2))
		self.assertEqual({size["item_code"] for size in self.get_listed().values()}, single_option_codes)
		self.assertEqual(self.get_options(), [(self.shade, ["Black", "Blue"])])

	def test_a_product_with_replaced_variants_can_be_deleted(self):
		self.save((self.shade, ["Black", "Blue"]), (self.storage, ["128 GB"]))

		delete_product(self.item_template)

		self.assertFalse(frappe.db.exists("Item", {"variant_of": self.item_template}))
		self.assertFalse(frappe.db.exists("Item", self.item_template))

	def test_a_removed_value_goes_off_sale_and_keeps_its_stock(self):
		self.save((self.shade, ["Black", "Blue"]), (self.storage, ["128 GB", "256 GB"]))
		blue = self.get_listed()[("Blue", "128 GB")]["item_code"]
		make_stock_entry(item_code=blue, qty=3, to_warehouse=self.warehouse, rate=100)

		result = self.save((self.shade, ["Black"]), (self.storage, ["128 GB", "256 GB"]))

		self.assertEqual(result["disabled"], 2)
		self.assertEqual({shade for shade, _storage in self.get_listed()}, {"Black"})
		self.assertEqual(self.is_disabled(blue), 1)
		self.assertEqual(
			frappe.db.get_value("Bin", {"item_code": blue, "warehouse": self.warehouse}, "actual_qty"), 3
		)

		result = self.save((self.shade, ["Black", "Blue"]), (self.storage, ["128 GB", "256 GB"]))

		self.assertEqual((result["created"], result["restored"]), (0, 2))
		self.assertEqual(self.get_listed()[("Blue", "128 GB")]["item_code"], blue)

	def test_a_variant_the_shop_no_longer_lists_stays_enabled_in_the_erp(self):
		"""//// Neoffice — its Website Item was deleted: the item is still sold at the till."""
		weight = create_attribute(f"Edit Weight {self.suffix}", "1 kg, 2 kg, 3 kg")["name"]
		self.save((self.shade, ["Black"]), (weight, ["1 kg", "2 kg"]))
		left = self.get_listed()[("Black", "2 kg")]["item_code"]
		frappe.db.set_value("Style Attribute Variant", {"item_style": self.item_template}, "is_published", 1)
		# //// Neoffice — a missing one was deleted without a word, and the test then blamed the shop.
		website_item = frappe.db.get_value("Website Item", {"item_code": left})
		self.assertTrue(website_item, "the size has no Website Item: nothing would be deleted")
		frappe.delete_doc("Website Item", website_item, force=True)
		self.assertNotIn(("Black", "2 kg"), self.get_listed())

		result = self.save((self.shade, ["Black"]), (weight, ["1 kg", "3 kg"]))

		self.assertEqual((result["created"], result["disabled"]), (1, 0))
		self.assertEqual(self.is_disabled(left), 0)
		self.assertEqual(set(self.get_listed()), {("Black", "1 kg"), ("Black", "3 kg")})

	def test_the_option_that_makes_the_pages_stays_first(self):
		with self.assertRaisesRegex(frappe.ValidationError, "makes the pages"):
			self.save((self.storage, ["128 GB"]), (self.shade, ["Black"]))
		self.assertEqual(self.get_options(), [(self.shade, ["Black", "Blue"])])

	def test_an_option_and_size_product_still_edits(self):
		item_template = self.add_product(
			options=[
				{"attribute": self.shade, "values": ["Black"]},
				{"attribute": SIZE_ATTRIBUTE, "values": ["S", "M"]},
			],
			price=500,
			sale_price=400,
		)
		before = {
			size["size"]: size["item_code"] for size in get_product(item_template)["variants"][0]["sizes"]
		}

		result = save_product_options(
			item_template,
			options=[
				{"attribute": self.shade, "values": ["Black"]},
				{"attribute": SIZE_ATTRIBUTE, "values": ["S", "M", "L"]},
			],
		)

		self.assertEqual((result["created"], result["disabled"]), (1, 0))
		sizes = {size["size"]: size for size in get_product(item_template)["variants"][0]["sizes"]}
		self.assertEqual(list(sizes), ["S", "M", "L"])
		self.assertEqual({label: sizes[label]["item_code"] for label in ("S", "M")}, before)
		self.assertEqual((sizes["L"]["default_rate"], sizes["L"]["sale_rate"]), (500, 400))

	def test_a_product_sold_by_sizes_keeps_its_one_page(self):
		item_template = self.add_product(options=[{"attribute": SIZE_ATTRIBUTE, "values": ["S", "M"]}])

		save_product_options(
			item_template, options=[{"attribute": SIZE_ATTRIBUTE, "values": ["S", "M", "L"]}]
		)

		product = get_product(item_template)
		self.assertEqual(product["option_attribute"], DEFAULT_OPTION_ATTRIBUTE)
		self.assertEqual([size["size"] for size in product["variants"][0]["sizes"]], ["S", "M", "L"])
		self.assertEqual(
			[(option["attribute"], option["values"]) for option in product["options"]],
			[(SIZE_ATTRIBUTE, ["S", "M", "L"])],
		)

	def test_a_variant_title_keeps_its_values_within_140_characters(self):
		self.assertEqual(
			get_variant_title("Phone", ["Black", "128 GB", "Matte"]), "Phone - Black - 128 GB / Matte"
		)
		self.assertEqual(get_variant_title("Tee", ["Standard", "S"]), "Tee - S")
		self.assertEqual(get_variant_title("Book", ["Standard", "One Size"]), "Book")

		title = get_variant_title("T" * 130, ["Black", "128 GB", "Matte"])
		self.assertEqual(len(title), TITLE_MAX_LENGTH)
		self.assertTrue(title.endswith("… - Black - 128 GB / Matte"))
