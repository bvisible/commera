# //// Neoffice — added file (no upstream equivalent): a supplier's line ships only once its goods arrived.
"""The order is prepared as Administrator; the packing and shipping are done by the merchant (Commera Admin)."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from commera.api.admin.fulfilment import fulfil_items, mark_processing
from commera.api.admin.inventory import add_source_columns
from commera.api.admin.orders import fulfil_order, get_order
from commera.roles import COMMERA_ADMIN
from commera.tests.test_admin_orders import COMPANY, make_test_sales_order
from commera.tests.test_stock_sources import FakeEngine
from commera.webshop_catalog import sources

MERCHANT = "stock-supply-merchant@example.com"


class TestStockSupply(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.store = self.create_warehouse("Supply Store")
		self.supplier_stock = self.create_warehouse("Supply Supplier")
		engine = FakeEngine(self.store, self.supplier_stock)
		patcher = patch.object(sources, "get_engine", lambda: engine)
		patcher.start()
		self.addCleanup(patcher.stop)
		create_user(MERCHANT, COMMERA_ADMIN)

	def create_warehouse(self, label: str) -> str:
		existing = frappe.db.get_value("Warehouse", {"warehouse_name": label, "company": COMPANY})
		if existing:
			return existing
		return (
			frappe.get_doc({"doctype": "Warehouse", "warehouse_name": label, "company": COMPANY})
			.insert(ignore_permissions=True)
			.name
		)

	def make_order(self, *warehouses: str):
		"""A submitted order with one line of 2 units per warehouse given."""
		order = make_test_sales_order(order_type="Shopping Cart", submit=False)
		first = order.items[0]
		first.warehouse = warehouses[0]
		for warehouse in warehouses[1:]:
			order.append(
				"items",
				{"item_code": first.item_code, "qty": 2, "rate": first.rate, "warehouse": warehouse},
			)
		order.save(ignore_permissions=True)
		order.submit()
		return order.reload()

	def receive(self, order, line, qty: float):
		"""A purchase order for the line, received in the store: what a Purchase Receipt writes."""
		supplier = frappe.get_doc(
			{"doctype": "Supplier", "supplier_name": f"ZZ Supply {frappe.generate_hash(length=8)}"}
		).insert(ignore_permissions=True)
		purchase_order = frappe.get_doc(
			{
				"doctype": "Purchase Order",
				"supplier": supplier.name,
				"company": COMPANY,
				"schedule_date": getdate(),
				"items": [
					{
						"item_code": line.item_code,
						"qty": line.qty,
						"rate": 10,
						"warehouse": self.store,
						"schedule_date": getdate(),
						"sales_order": order.name,
						"sales_order_item": line.name,
					}
				],
			}
		).insert(ignore_permissions=True)
		purchase_order.submit()
		frappe.db.set_value("Purchase Order Item", purchase_order.items[0].name, "received_qty", qty)
		return purchase_order.name

	def merchant(self):
		return self.set_user(MERCHANT)

	def test_the_inventory_tells_the_suppliers_stock_apart(self):
		item_code = make_test_sales_order(submit=False).items[0].item_code
		sources.get_engine().quantities[item_code] = {self.store: 2, self.supplier_stock: 10}
		rows = [{"item_code": item_code}]

		self.assertTrue(add_source_columns(rows))

		self.assertEqual((rows[0]["at_supplier"], rows[0]["sellable"], rows[0]["on_order"]), (10, 12, 0))

	def test_a_supplier_line_waits_for_its_goods(self):
		order = self.make_order(self.supplier_stock)

		with self.merchant():
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				fulfil_items(order.name)
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				mark_processing(order.name)
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				fulfil_order(order.name)
			detail = get_order(order.name)

		self.assertEqual(detail["unfulfilled_lines"][0]["waiting"], 2)
		self.assertEqual(detail["items"][0]["source"]["label"], "Supplier")

	def test_received_goods_ship_from_where_they_arrived(self):
		order = self.make_order(self.supplier_stock)
		purchase_order = self.receive(order, order.items[0], 2)

		with self.merchant():
			detail = get_order(order.name)
			note = fulfil_items(order.name)["delivery_note"]

		self.assertEqual(detail["items"][0]["source"]["purchase_orders"], [purchase_order])
		self.assertEqual(detail["unfulfilled_lines"][0]["waiting"], 0)
		rows = frappe.get_all("Delivery Note Item", {"parent": note}, ["warehouse", "qty"])
		self.assertEqual([(row.warehouse, row.qty) for row in rows], [(self.store, 2)])

	def test_only_what_arrived_can_be_picked(self):
		order = self.make_order(self.supplier_stock)
		self.receive(order, order.items[0], 1)
		line = order.items[0]

		with self.merchant():
			with self.assertRaisesRegex(frappe.ValidationError, "still expected"):
				fulfil_items(order.name, [{"so_detail": line.name, "qty": 2}])
			note = fulfil_items(order.name)["delivery_note"]

		self.assertEqual(frappe.db.get_value("Delivery Note Item", {"parent": note}, "qty"), 1)

	def test_the_stores_line_leaves_without_waiting_for_the_suppliers(self):
		order = self.make_order(self.store, self.supplier_stock)
		store_line, supplier_line = order.items

		with self.merchant():
			note = fulfil_items(order.name)["delivery_note"]
			detail = get_order(order.name)

		shipped = frappe.get_all("Delivery Note Item", {"parent": note}, pluck="so_detail")
		self.assertEqual(shipped, [store_line.name])
		self.assertEqual(
			[(row["so_detail"], row["waiting"]) for row in detail["unfulfilled_lines"]],
			[(supplier_line.name, 2)],
		)
