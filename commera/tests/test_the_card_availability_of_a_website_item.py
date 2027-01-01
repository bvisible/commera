# //// Neoffice — added file (no upstream equivalent)
"""What a website item's product card says of its stock, from Commera's own count (R14, pas 5).

The desk's stock status (neoffice_theme.stock) asks it through the hook `shop_availability_provider`; webshop's
`get_web_item_stock_availability` was the answer until now, and the two agree on every website item of a clone
of production (1363 of 1363, read-only measure of 23.12)."""

import importlib
import unittest
from unittest.mock import patch

import frappe

from commera import hooks
from commera.webshop_catalog import sources, stock

COUNT = "commera.catalog.stock.get_available_stocks"


def make_item(**values) -> frappe._dict:
	return frappe._dict(
		{"item_code": "ITEM-A", "website_warehouse": "Store - X", "on_backorder": 0, **values}
	)


def counted(in_stock, quantity):
	return {"ITEM-A": {"in_stock": in_stock, "stock_qty": quantity, "unlimited": 0}}


class TestTheCardAvailability(unittest.TestCase):
	def ask(self, item, *, is_stock_item=1, engine=None, count=None, parts=None):
		count = count or (lambda codes, warehouse: counted(0, 0.0))
		with (
			patch("frappe.get_cached_value", return_value=is_stock_item),
			patch.object(sources, "get_engine", return_value=engine),
			patch.object(stock, "get_bundle_parts", return_value=parts or {}),
			patch(COUNT, side_effect=count) as counting,
		):
			return stock.get_card_availability(item), counting

	def test_an_item_on_backorder_is_never_counted_in_stock_and_nothing_is_counted(self):
		answer, counting = self.ask(make_item(on_backorder=1), count=lambda *a: counted(1, 9.0))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (False, 0))
		counting.assert_not_called()

	def test_a_stock_item_in_its_warehouse_says_what_the_warehouse_holds(self):
		answer, _ = self.ask(make_item(), count=lambda codes, warehouse: counted(1, 4.0))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (True, 4.0))

	def test_an_item_that_may_be_ordered_beyond_its_stock_is_out_of_stock_while_its_warehouse_is_empty(self):
		# The count's own flag says yes for it (unlimited); the card says what the quantity says.
		answer, _ = self.ask(make_item(), count=lambda codes, warehouse: counted(1, 0.0))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (False, 0))

	def test_an_empty_warehouse_says_out_of_stock(self):
		answer, _ = self.ask(make_item(), count=lambda codes, warehouse: counted(0, 0.0))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (False, 0))

	def test_the_count_is_asked_for_the_warehouse_of_the_item(self):
		asked = []
		self.ask(
			make_item(), count=lambda codes, warehouse: asked.append((codes, warehouse)) or counted(0, 0.0)
		)
		self.assertEqual(asked, [(["ITEM-A"], "Store - X")])

	def test_a_stock_item_without_a_warehouse_has_no_stock(self):
		answer, counting = self.ask(make_item(website_warehouse=None))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (False, 0))
		counting.assert_not_called()

	def test_a_service_is_in_stock_with_or_without_a_warehouse(self):
		for warehouse in (None, "Store - X"):
			answer, _ = self.ask(make_item(website_warehouse=warehouse), is_stock_item=0)
			self.assertEqual((bool(answer.in_stock), answer.stock_qty), (True, 0), warehouse)

	def test_a_bundle_is_in_stock_while_every_part_is(self):
		parts = {"ITEM-A": [("PART-1", 1.0), ("PART-2", 2.0)]}
		both = lambda codes, warehouse: {code: {"in_stock": 1, "stock_qty": 3.0} for code in codes}  # noqa: E731
		answer, _ = self.ask(make_item(), is_stock_item=0, parts=parts, count=both)
		self.assertTrue(answer.in_stock)

	def test_a_bundle_is_out_of_stock_as_soon_as_one_part_is(self):
		parts = {"ITEM-A": [("PART-1", 1.0), ("PART-2", 2.0)]}
		second_out = lambda codes, warehouse: {  # noqa: E731
			code: {"in_stock": int(code == "PART-1"), "stock_qty": 0.0} for code in codes
		}
		answer, _ = self.ask(make_item(), is_stock_item=0, parts=parts, count=second_out)
		self.assertFalse(answer.in_stock)

	def test_the_sources_of_a_product_sold_from_several_stocks_are_summed_and_the_count_is_not_asked(self):
		class Engine:
			@staticmethod
			def get_aggregate_stock(item_code):
				return frappe._dict(in_stock=1, stock_qty=7.0)

		answer, counting = self.ask(make_item(), engine=Engine, count=lambda *a: counted(0, 0.0))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (True, 7.0))
		counting.assert_not_called()

	def test_an_engine_that_has_no_sources_for_the_item_leaves_the_warehouse_count(self):
		class Engine:
			@staticmethod
			def get_aggregate_stock(item_code):
				return None

		answer, _ = self.ask(make_item(), engine=Engine, count=lambda codes, warehouse: counted(1, 2.0))
		self.assertEqual((bool(answer.in_stock), answer.stock_qty), (True, 2.0))


class TestTheHook(unittest.TestCase):
	def test_the_desk_finds_the_function_through_the_hook(self):
		self.assertEqual(
			hooks.shop_availability_provider, ["commera.webshop_catalog.stock.get_card_availability"]
		)
		module_name, function_name = hooks.shop_availability_provider[0].rsplit(".", 1)
		self.assertIs(
			getattr(importlib.import_module(module_name), function_name), stock.get_card_availability
		)
