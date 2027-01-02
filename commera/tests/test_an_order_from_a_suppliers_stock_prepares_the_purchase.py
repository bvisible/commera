# //// Neoffice — added file (no upstream equivalent)
"""A sale from a supplier's stock prepares its purchase without the webshop, whose hooks used to do it.

What breaks if this is wrong: a shop takes the money for goods its supplier holds, and nothing is ever ordered."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.tests.roles import as_role
from frappe.utils import today

from commera.doctype_owner import is_doctype_loadable
from commera.multi_warehouse import events, procurement
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_old_shop_promises import get_company, make_item, make_warehouse

WEBSHOP_IS_HERE = "webshop" in frappe.get_installed_apps()


@unittest.skipIf(WEBSHOP_IS_HERE, "the webshop's own hooks do it there")
@unittest.skipUnless(is_doctype_loadable("Webshop Settings"), "this site has no settings of the shop")
class TestASaleFromASuppliersStock(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_document_cache, "Webshop Settings", "Webshop Settings")
		self.addCleanup(frappe.db.rollback)
		ensure_fiscal_year()
		self.company, self.item = get_company(), make_item()
		self.store, self.far = make_warehouse("ZZ Purchase Store"), make_warehouse("ZZ Purchase Supplier")
		self.supplier = self.make({"doctype": "Supplier", "supplier_name": "ZZ Purchase Partner"})
		self.buyer = self.make(
			{"doctype": "Customer", "customer_name": "ZZ Purchase Buyer", "customer_type": "Individual"}
		)
		self.switch(enable_multi_warehouse=1, enable_supplier_procurement=1)

	def make(self, values: dict) -> str:
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def switch(self, **switches):
		settings = frappe.get_doc("Webshop Settings")
		settings.update({"procurement_mode": "Purchase Order", **switches})
		settings.set("warehouse_sources", [])
		settings.append("warehouse_sources", {"warehouse": self.store, "display_label": "Store"})
		settings.append(
			"warehouse_sources",
			{
				"warehouse": self.far,
				"display_label": "Supplier",
				"is_supplier_source": 1,
				"supplier": self.supplier,
				"receiving_warehouse": self.store,
			},
		)
		settings.flags.ignore_mandatory = True
		settings.save(ignore_permissions=True)

	def sell(self, doctype: str, *lines):
		sale = frappe.new_doc(doctype)
		sale.update({"customer": self.buyer, "company": self.company})
		if doctype == "Sales Order":
			sale.update({"transaction_date": today(), "delivery_date": today()})
		for warehouse, qty in lines:
			sale.append("items", {"item_code": self.item, "qty": qty, "rate": 20, "warehouse": warehouse})
		sale.insert(ignore_permissions=True)
		with as_role("accountant" if doctype == "Sales Invoice" else "sales_user"):
			sale.submit()
		return sale

	def get_purchases(self) -> list:
		return frappe.get_all(
			"Purchase Order Item",
			filters={"item_code": self.item},
			fields=["parent", "qty", "warehouse", "sales_order", "sales_order_item", "docstatus"],
		)

	def test_an_order_prepares_the_purchase_of_what_the_supplier_holds_and_of_nothing_else(self):
		order = self.sell("Sales Order", (self.store, 3), (self.far, 1))
		(line,) = self.get_purchases()
		self.assertEqual((line.qty, line.warehouse, line.docstatus), (1, self.store, 0))
		self.assertEqual((line.sales_order, line.sales_order_item), (order.name, order.items[1].name))
		self.assertEqual(frappe.db.get_value("Purchase Order", line.parent, "supplier"), self.supplier)

	def test_an_invoice_typed_without_an_order_prepares_it_too(self):
		self.sell("Sales Invoice", (self.far, 2))
		(line,) = self.get_purchases()
		self.assertEqual((line.qty, line.docstatus, line.sales_order), (2, 0, None))

	def test_an_order_from_the_store_alone_buys_nothing(self):
		self.sell("Sales Order", (self.store, 3))
		self.assertEqual(self.get_purchases(), [])

	def test_a_shop_that_does_not_buy_by_itself_buys_nothing(self):
		self.switch(enable_multi_warehouse=1, enable_supplier_procurement=0)
		self.sell("Sales Order", (self.far, 1))
		self.assertEqual(self.get_purchases(), [])

	def test_the_order_says_when_the_goods_of_the_supplier_arrive(self):
		order = self.sell("Sales Order", (self.far, 1))
		receipt = frappe.new_doc("Purchase Receipt")
		receipt.update({"supplier": self.supplier, "company": self.company})
		receipt.append(
			"items",
			{
				"item_code": self.item,
				"qty": 1,
				"rate": 10,
				"warehouse": self.store,
				"sales_order": order.name,
				"sales_order_item": order.items[0].name,
			},
		)
		receipt.insert(ignore_permissions=True)
		with as_role("stock_manager"):
			receipt.submit()
		said = frappe.get_all(
			"Comment",
			filters={
				"reference_doctype": "Sales Order",
				"reference_name": order.name,
				"comment_type": "Info",
			},
			pluck="content",
		)
		self.assertEqual(len([text for text in said if receipt.name in text]), 1, said)


class TestWhoDoesIt(unittest.TestCase):
	PAIRS = (
		("on_order_submit", "process_sales_order"),
		("on_invoice_submit", "process_sales_invoice"),
		("on_receipt_submit", "notify_sales_orders_on_receipt"),
	)

	def count(self, engine, apps) -> list[int]:
		called = []
		for event, work in self.PAIRS:
			with (
				patch.object(events, "get_engine", return_value=engine),
				patch("frappe.get_installed_apps", return_value=apps),
				patch.object(procurement, work) as done,
			):
				getattr(events, event)(frappe._dict(name="X"))
			called.append(done.call_count)
		return called

	def test_commera_does_it_where_the_webshop_is_gone(self):
		self.assertEqual(self.count(object(), ["frappe", "commera"]), [1, 1, 1])

	def test_the_webshop_does_it_where_it_is_still_installed(self):
		self.assertEqual(self.count(object(), ["frappe", "commera", "webshop"]), [0, 0, 0])

	def test_nobody_does_it_where_the_shop_sells_from_one_stock(self):
		self.assertEqual(self.count(None, ["frappe", "commera"]), [0, 0, 0])
