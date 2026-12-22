# //// Neoffice — added file (no upstream equivalent)
"""A search with a filter ticked ("On sale", "In stock") reads the words as it does without one: every word
found, in any order, in any field of the page."""

from unittest.mock import patch

import frappe

from commera.localization import register
from commera.sdk import catalog
from commera.storefront_cache import bump_epochs
from commera.tests.test_localization import use_storefront_languages
from commera.tests.test_promotion import PRODUCT, PromotionCase


class TestSearchWordsWithAFilter(PromotionCase):
	def setUp(self):
		super().setUp()
		self.token = f"zzparka{self.suffix.lower()}"
		frappe.db.set_value(PRODUCT, self.variant.name, "display_name", "Plain Linen Thing")
		frappe.db.set_value(PRODUCT, self.second.name, "display_name", f"{self.token.title()} Outdoor Blue")
		frappe.db.set_value(PRODUCT, self.second.name, "item_group", self.item_group)
		self.colour = frappe.db.get_value(PRODUCT, self.second.name, "attribute_value")
		self.make_rule([self.second_size])

	def found(self, query, **filters):
		page = catalog.search(query, page_size=48, **filters)
		return {card["id"] for card in page["products"]}

	def test_the_words_are_found_in_any_order_with_the_on_sale_filter(self):
		self.assertEqual(self.found(f"outdoor {self.token}", on_sale=True), {self.second.name})
		self.assertEqual(self.found(f"blue outdoor {self.token}", on_sale=True), {self.second.name})
		self.assertEqual(self.found(f"{self.token} blue", on_sale=True), {self.second.name})

	def test_the_words_are_found_in_different_fields_of_the_page(self):
		# The colour is one field, the group another, the name a third.
		self.assertEqual(self.found(f"{self.colour} {self.token}", on_sale=True), {self.second.name})
		self.assertEqual(self.found(f"onboarding {self.token}", on_sale=True), {self.second.name})

	def test_a_word_the_page_lacks_leaves_it_out(self):
		self.assertEqual(self.found(f"{self.token} nosuchword", on_sale=True), set())

	def test_the_words_are_found_in_any_order_with_the_in_stock_filter(self):
		frappe.get_doc(
			{"doctype": "Bin", "item_code": self.second_size, "warehouse": self.warehouse, "actual_qty": 5}
		).insert(ignore_permissions=True)
		bump_epochs("stock", "catalog", immediate=True)
		self.addCleanup(bump_epochs, "stock", "catalog", immediate=True)

		self.assertEqual(self.found(f"blue {self.token}", in_stock=True), {self.second.name})
		self.assertEqual(self.found(f"blue {self.token} nosuchword", in_stock=True), set())

	def test_the_words_are_found_in_the_translated_name_with_a_filter(self):
		use_storefront_languages(self, default="en", published=("en", "fr"))
		with patch("commera.search.sync.frappe.enqueue"):
			register(PRODUCT, self.second.name, "display_name", "fr", f"{self.token.title()} Veste Rouge")

		self.assertEqual(self.found(f"rouge {self.token}", on_sale=True), {self.second.name})
		self.assertEqual(self.found(f"veste outdoor {self.token}", on_sale=True), {self.second.name})
		self.assertEqual(self.found(f"rouge {self.token} nosuchword", on_sale=True), set())
