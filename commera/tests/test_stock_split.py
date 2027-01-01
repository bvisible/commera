# //// Neoffice — added file (no upstream equivalent)
"""The "In stock" filter names the fewer pages, those in stock or the others, and keeps the same ones either way."""

from unittest.mock import patch

import frappe
from frappe.query_builder import DocType

from commera.catalog import stock
from commera.tests.test_promotion import PromotionCase
from commera.webshop_catalog import stock_filter


class TestStockSplit(PromotionCase):
	def setUp(self):
		super().setUp()
		# A third page: with two, neither side of the split is the smaller one on an empty site.
		template = self.make_item_template()
		size = self.make_size_item("S", template)
		self.third = self.make_style_attribute_variant({"S": size}, template)
		self.third.db_set("is_published", 1)
		self.refresh()

	def split(self, in_stock):
		with patch.object(
			stock,
			"get_available_stocks",
			lambda codes, _warehouse: {code: {"in_stock": int(in_stock(code))} for code in codes},
		):
			return stock_filter.split_by_stock("Any warehouse")

	def listed(self, split):
		page = DocType("Style Attribute Variant")
		with patch.object(stock_filter, "get_stock_split", return_value=split):
			query = frappe.qb.from_(page).select(page.name).where(stock_filter.page_is_in_stock(page))
			return set(query.run(pluck=True))

	def test_the_side_with_fewer_pages_is_named(self):
		alone = self.second_size
		nearly_all, nearly_none = (
			self.split(lambda code: code != alone),
			self.split(lambda code: code == alone),
		)

		self.assertIn(self.second.name, nearly_all["out"])
		self.assertEqual(nearly_none, {"in": [self.second.name]})

	def test_both_sides_keep_the_same_pages(self):
		published = set(frappe.get_all("Style Attribute Variant", filters={"is_published": 1}, pluck="name"))
		kept = published - {self.second.name}

		self.assertEqual(self.listed({"out": [self.second.name]}), kept)
		self.assertEqual(self.listed({"in": sorted(kept)}), kept)

	def test_an_unpublished_page_is_never_in_stock(self):
		self.second.db_set("is_published", 0)
		self.assertNotIn(self.second.name, self.listed({"out": []}))
