# //// Neoffice — added file (no upstream equivalent)
"""A site where Commera is installed but its shop was never opened has no access key on its orders (Webshop serves it, and reads its
stock here): no order waits to be confirmed there, and nothing may ask the database for a column it does not have."""

from unittest.mock import patch

import frappe

from commera.catalog import stock as upstream
from commera.multi_warehouse import sources
from commera.tests.test_webshop_stock_seams import StockSeamCase
from commera.webshop_catalog import stock

KEY = "custom_order_access_key"


def refuse(*_args, **_kwargs):
	raise frappe.db.OperationalError(1054, f"Unknown column '{KEY}' in 'WHERE'")


class TestNoAccessKeyColumn(StockSeamCase):
	def setUp(self):
		super().setUp()
		has_column = frappe.db.has_column
		for target, name, stand_in in (
			(frappe.db, "has_column", lambda doctype, column: column != KEY and has_column(doctype, column)),
			(upstream, "has_unconfirmed_orders", refuse),
			(upstream, "is_unconfirmed_order", refuse),
		):
			patcher = patch.object(target, name, stand_in)
			patcher.start()
			self.addCleanup(patcher.stop)
		self.group = self.make_warehouse("Group", is_group=1)
		self.full, self.in_debt = (self.make_warehouse(label, self.group) for label in ("Full", "In debt"))
		self.set_bin(self.item, self.full, 5)
		self.set_bin(self.item, self.in_debt, 1, reserved=3)

	def test_the_stock_of_a_source_is_read(self):
		self.assertEqual(sources.get_bin_quantity(self.item, self.full), 5)

	def test_the_stock_of_a_group_is_read_even_when_one_warehouse_owes(self):
		self.assertEqual(sources.get_bin_quantity(self.item, self.group), 5)

	def test_the_stock_of_the_shop_is_read(self):
		self.assertEqual(self.get_stock(self.group)["stock_qty"], 5)

	def test_what_the_confirmed_orders_wait_for_is_read(self):
		self.assertEqual(stock.get_owed_to_shoppers([self.item], self.in_debt), {})
