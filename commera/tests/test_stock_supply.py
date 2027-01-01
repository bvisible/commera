# //// Neoffice — added file (no upstream equivalent): a supplier's line ships only once its goods arrived.
"""The order is prepared as Administrator; the packing and shipping are done by the merchant (Commera Admin)."""

from unittest.mock import patch

import frappe
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from erpnext.stock.stock_ledger import NegativeStockError
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from commera.api.admin import neo_inventory
from commera.api.admin.fulfilment import fulfil_items, mark_package_fulfilled, mark_processing
from commera.api.admin.neo_inventory import add_source_columns
from commera.api.admin.orders import fulfil_order, get_order
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.roles import COMMERA_ADMIN
from commera.tests.test_admin_orders import COMPANY, make_test_sales_order
from commera.tests.test_stock_sources import FakeEngine
from commera.webshop_catalog import sources, supply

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

	def hold_in_stock(self, item_code: str, warehouse: str, qty: float):
		frappe.get_doc(
			{"doctype": "Bin", "item_code": item_code, "warehouse": warehouse, "actual_qty": qty}
		).insert(ignore_permissions=True)

	def test_a_shipment_short_of_stock_says_which_line_and_what_to_do(self):
		order = self.make_stock_order(3)

		with self.set_user(MERCHANT):
			for ship in (fulfil_items, fulfil_order):
				with self.assertRaises(frappe.ValidationError) as refusal:
					ship(order.name)
				# upstream's words (packages.validate_delivery_stock): ours follow for what is reserved elsewhere
				self.assertIn("ZZ Short Item: 3 needed, 0 available", str(refusal.exception))
				self.assertIn("ship what you have", str(refusal.exception))

	def test_a_package_short_of_stock_is_refused_the_same_way(self):
		order = self.make_stock_order(3)
		frappe.db.savepoint("refused_package")
		with self.set_user(MERCHANT), self.assertRaisesRegex(frappe.ValidationError, "3 needed, 0 available"):
			mark_processing(order.name)
		frappe.db.rollback(
			save_point="refused_package"
		)  # as the request does: the package is checked once written

		item_code = order.items[0].item_code
		self.stock(item_code, 3)
		with self.set_user(MERCHANT):
			note = mark_processing(order.name)["delivery_note"]
		make_stock_entry(item_code=item_code, from_warehouse=self.store, qty=3, company=COMPANY)
		with self.set_user(MERCHANT), self.assertRaisesRegex(frappe.ValidationError, "3 needed, 0 available"):
			mark_package_fulfilled(order.name, note)

	def test_stock_reserved_for_another_order_is_named_as_such(self):
		order = self.make_stock_order(3)
		line = order.items[0]
		other = self.make_stock_order(3, line.item_code)
		self.stock(line.item_code, 3)
		self.reserve_in_store(other, other.items[0], 3)

		with self.set_user(MERCHANT), self.assertRaises(NegativeStockError) as refusal:
			fulfil_items(order.name)

		self.assertIn("3 to ship, 3 in stock (Store).", str(refusal.exception))
		self.assertIn("Reserved for other orders: 3.", str(refusal.exception))

	def test_a_shipment_with_its_stock_there_leaves(self):
		order = self.make_stock_order(3)
		self.stock(order.items[0].item_code, 3)

		with self.set_user(MERCHANT):
			note = fulfil_items(order.name)["delivery_note"]

		self.assertEqual(frappe.db.get_value("Delivery Note", note, "docstatus"), 1)

	def stock(self, item_code: str, qty: float):
		make_stock_entry(item_code=item_code, to_warehouse=self.store, qty=qty, company=COMPANY, rate=10)

	def make_stock_order(self, qty: float, item_code: str | None = None):
		"""A submitted order of an item kept in stock; without stock of its own unless a test brings it."""
		order = make_test_sales_order(order_type="Shopping Cart", submit=False)
		if not item_code:
			item_code = f"ZZ-SHORT-{frappe.generate_hash(length=8)}"
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": item_code,
					"item_name": "ZZ Short Item",
					"item_group": frappe.db.get_value("Item", order.items[0].item_code, "item_group"),
					"stock_uom": "Nos",
					"is_stock_item": 1,
					"valuation_rate": 10,
				}
			).insert(ignore_permissions=True)
		order.items = []
		order.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				"rate": 10,
				"warehouse": self.store,
				"delivery_date": getdate(),
			},
		)
		order.save(ignore_permissions=True)
		order.submit()
		return order.reload()

	def test_the_inventory_tells_the_suppliers_stock_apart(self):
		sources.get_engine().quantities["ZZ-SUPPLY-ITEM"] = {self.store: 2, self.supplier_stock: 10}
		rows = [{"item_code": "ZZ-SUPPLY-ITEM"}]

		with self.set_user(MERCHANT):
			self.assertTrue(add_source_columns(rows))

		self.assertEqual((rows[0]["at_supplier"], rows[0]["sellable"], rows[0]["on_order"]), (10, 12, 0))

	def test_goods_reserved_for_a_supplier_line_are_committed_in_the_store(self):
		"""Received for an order whose line stays on the supplier's warehouse: not available to anyone else."""
		order = self.make_order(self.supplier_stock)
		line = order.items[0]
		self.reserve_in_store(order, line, 2)
		rows = [{"item_code": line.item_code, "committed": 1}]

		with (
			self.set_user(MERCHANT),
			patch.object(neo_inventory.store_config, "get_ecommerce_warehouse", return_value=self.store),
		):
			add_source_columns(rows)

		self.assertEqual(rows[0]["committed"], 3)

	def reserve_in_store(self, order, line, qty: float):
		"""The row ERPNext writes when goods received for an order line are held in the store."""
		frappe.get_doc(
			{
				"doctype": "Stock Reservation Entry",
				"name": f"ZZ-SRE-{frappe.generate_hash(length=8)}",
				"docstatus": 1,
				"status": "Reserved",
				"item_code": line.item_code,
				"warehouse": self.store,
				"voucher_type": "Sales Order",
				"voucher_no": order.name,
				"voucher_detail_no": line.name,
				"reserved_qty": qty,
				"delivered_qty": 0,
				"company": COMPANY,
			}
		).db_insert()

	def test_a_supplier_line_waits_for_its_goods(self):
		order = self.make_order(self.supplier_stock)

		with self.set_user(MERCHANT):
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				fulfil_items(order.name)
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				mark_processing(order.name)
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				fulfil_order(order.name)
			detail = get_order(order.name)

		self.assertEqual(detail["unfulfilled_lines"][0]["waiting"], 2)
		self.assertEqual(detail["items"][0]["source"]["label"], "Supplier")

	def test_the_buyers_order_page_names_each_lines_stock(self):
		order = self.make_order(self.store, self.supplier_stock)

		with self.set_user(MERCHANT):
			view = build_order_detail_view(order.name)

		notes = [line["source_note"].split(" ")[0] for line in view["unfulfilled_items"]]
		self.assertEqual(notes, ["Store", "Supplier"])

	def test_a_line_that_left_expects_nothing_more(self):  # role-check: ok the order is the scene
		line = self.make_order(self.store).items[0]
		self.assertIn("Expected delivery", sources.get_order_line_notes([line.name])[line.name])
		line.db_set({"delivered_qty": line.qty, "delivery_date": add_days(getdate(), -1)})
		self.assertEqual(sources.get_order_line_notes([line.name]), {line.name: "Store"})
		self.assertIsNone(supply.read_line_supply(line.parent)[line.name].expected_date)
		line.db_set("delivery_date", getdate())  # on its way: the day is still worth saying
		self.assertIn("Expected delivery", sources.get_order_line_notes([line.name])[line.name])
		line.db_set({"delivered_qty": 0, "returned_qty": line.qty})  # it came back: nobody waits for it
		self.assertEqual(sources.get_order_line_notes([line.name]), {line.name: "Store"})
		self.assertIsNone(supply.read_line_supply(line.parent)[line.name].expected_date)

	def test_a_cancelled_order_expects_nothing_more(self):  # role-check: ok the order is the scene
		by_its_document, by_its_credit_note = self.make_order(self.store), self.make_order(self.store)
		by_its_document.cancel()
		by_its_credit_note.db_set("custom_ecommerce_status", "Cancelled")
		for order in (by_its_document, by_its_credit_note):
			line = order.items[0].name
			self.assertEqual(sources.get_order_line_notes([line]), {line: "Store"})
			self.assertIsNone(supply.read_line_supply(order.name)[line].expected_date)

	def test_the_suppliers_own_stock_ships_nothing(self):
		"""No purchase order was placed, or its draft was deleted: nothing arrived, whatever it holds."""
		order = self.make_order(self.supplier_stock)
		self.hold_in_stock(order.items[0].item_code, self.supplier_stock, 5)

		with self.set_user(MERCHANT):
			with self.assertRaisesRegex(frappe.ValidationError, "expected from the supplier"):
				fulfil_order(order.name)
			detail = get_order(order.name)

		self.assertEqual(detail["unfulfilled_lines"][0]["waiting"], 2)

	def test_received_goods_ship_from_where_they_arrived(self):
		order = self.make_order(self.supplier_stock)
		purchase_order = self.receive(order, order.items[0], 2)

		with self.set_user(MERCHANT):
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

		with self.set_user(MERCHANT):
			with self.assertRaisesRegex(frappe.ValidationError, "still expected"):
				fulfil_items(order.name, [{"so_detail": line.name, "qty": 2}])
			note = fulfil_items(order.name)["delivery_note"]

		self.assertEqual(frappe.db.get_value("Delivery Note Item", {"parent": note}, "qty"), 1)

	def test_goods_that_arrived_in_two_places_are_all_there(self):
		"""A part packed where it was brought: the rest, held elsewhere, is not waited for any more."""
		line = frappe._dict(delivered_qty=0)

		def held(**places):
			return [
				frappe._dict(warehouse=name, reserved_qty=qty, delivered_qty=0, received_qty=qty)
				for name, qty in places.items()
			]

		cases = {
			"packed at the counter, the rest in the store": (
				(None, held(counter=3, store=2), {"counter": 3}),
				(5, {"store": 2}),
			),
			"nothing packed: a package leaves from one place": (
				(None, held(counter=3, store=2), None),
				(3, {"counter": 3}),
			),
			"brought from the store it was received in": (
				(held(store=4), None, {"counter": 3}),
				(4, {"store": 1}),
			),
			"brought in part from there": (
				(held(counter=1, store=2), None, {"counter": 2}),
				(3, {"store": 1}),
			),
		}
		for case, (places, expected) in cases.items():
			with self.subTest(case):
				self.assertEqual(supply.read_arrived(line, *places), expected)
		self.assertEqual(
			supply.read_arrived(line, None, held(counter=2, store=1), is_collected=True),
			(3, {"counter": 2, "store": 1}),
		)

	def test_the_stores_line_leaves_without_waiting_for_the_suppliers(self):
		order = self.make_order(self.store, self.supplier_stock)
		store_line, supplier_line = order.items

		with self.set_user(MERCHANT):
			note = fulfil_items(order.name)["delivery_note"]
			detail = get_order(order.name)

		shipped = frappe.get_all("Delivery Note Item", {"parent": note}, pluck="so_detail")
		self.assertEqual(shipped, [store_line.name])
		self.assertEqual(
			[(row["so_detail"], row["waiting"]) for row in detail["unfulfilled_lines"]],
			[(supplier_line.name, 2)],
		)
