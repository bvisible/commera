# //// Neoffice — added file (no upstream equivalent)
"""A Pricing Rule set on a Brand puts the pages of that brand on sale, as one set on an item or a group does."""

import frappe

from commera.catalog.grid import get_product_list
from commera.tests.test_promotion import PromotionCase
from commera.webshop_catalog import promotion


class TestPromotionOnABrand(PromotionCase):
	def setUp(self):
		super().setUp()
		self.brand = self.make_brand(f"ZZ Rule Brand {self.suffix}")
		self.other_brand = self.make_brand(f"ZZ Other Brand {self.suffix}")
		for code in (self.second_template, self.second_size):
			frappe.db.set_value("Item", code, "brand", self.brand)
		for code in (self.item_template, *self.size_item_codes):
			frappe.db.set_value("Item", code, "brand", self.other_brand)
		self.refresh()

	def make_brand(self, name):
		return frappe.get_doc({"doctype": "Brand", "brand": name}).insert(ignore_permissions=True).name

	def get_pages(self):
		return [self.variant.name, self.second.name]

	def get_on_sale(self, **arguments):
		"""Of the two pages, those "On sale" keeps: the site's own products are no part of the test."""
		cards = get_product_list({"has_discount": 1}, product_list=self.get_pages(), page_length=48)
		return {card["name"] for card in cards}

	def get_marks(self):
		marks = promotion.get_marks(self.get_pages())
		return {page: marks.get(page) for page in self.get_pages()}

	def make_brand_rule(self, *brands, **values):
		return self.make_rule(apply_on="Brand", brands=[{"brand": brand} for brand in brands], **values)

	def test_a_rule_on_a_brand_puts_its_pages_on_sale(self):
		self.assertEqual(self.get_on_sale(), set())

		self.make_brand_rule(self.brand)

		self.assertEqual(self.get_on_sale(), {self.second.name})

	def test_a_rule_on_a_brand_marks_the_cards_of_that_brand_only(self):
		self.make_brand_rule(self.brand)

		marks = self.get_marks()

		self.assertIsNotNone(marks[self.second.name])
		self.assertIsNone(marks[self.variant.name])

	def test_a_rule_on_two_brands_covers_the_pages_of_both(self):
		self.make_brand_rule(self.brand, self.other_brand)

		self.assertEqual(self.get_on_sale(), {self.second.name, self.variant.name})

	def test_a_rule_on_a_brand_that_is_off_or_out_of_date_does_not_count(self):
		rule = self.make_brand_rule(self.brand)
		frappe.db.set_value("Pricing Rule", rule.name, "disable", 1)
		self.refresh()

		self.assertEqual(self.get_on_sale(), set())

	def test_a_page_with_no_brand_is_not_on_sale_whatever_the_rule(self):
		frappe.db.set_value("Item", self.second_template, "brand", None)
		frappe.db.set_value("Item", self.second_size, "brand", None)
		self.make_brand_rule(self.brand)

		self.assertEqual(self.get_on_sale(), set())
