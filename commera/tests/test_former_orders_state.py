# //// Neoffice — added file (no upstream equivalent)
"""An order the former shop delivered has a note of the desk alone, that says nothing: the takeover says it is delivered, and
the buyer's list, its page, the merchant's list, and its tabs all read it."""

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase

from commera.api.admin.orders import ORDER_TABS, fulfil_order, get_order, get_orders
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.orders.shopper_view.order_list import build_order_list_view
from commera.orders.status import update_sales_order_ecommerce_status
from commera.platform.compat import make_delivery_note, make_sales_invoice
from commera.sdk import STORE_ORDER_TYPE
from commera.shipping.testing import insert_shipment_record
from commera.tests.test_admin_orders import acting_as, credit_note_against_invoice, make_test_sales_order
from commera.tests.test_order_access import make_website_user
from commera.webshop_catalog import migration

DELIVERED_ON = "2023-05-04"
SAYS = "custom_fulfilment_status"
NEVER_COUNTED = "Waiting for Approval"  # what the new column gives an order older than it


class TestWhereAnOrderIs(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.shopper = make_website_user()

	def make_order(self, order_type=STORE_ORDER_TYPE):
		order = make_test_sales_order(order_type=order_type)
		# //// Neoffice — these orders chose cash on delivery: the takeover blanks the mode of one with no key from its first minute.
		order.db_set(
			{
				"owner": self.shopper,
				"custom_order_access_key": frappe.generate_hash(length=32),
				"custom_order_access_key_issued_on": order.creation,
			}
		)
		return order

	def deliver_at_the_desk(self, order, qty=None):
		with acting_as("warehouse"):
			note = make_delivery_note(order.name)
			if qty:
				note.items[0].qty = qty
			note.insert()
			note.submit()
		note.db_set("posting_date", DELIVERED_ON)
		return note

	def take_over(self, *orders) -> dict:
		for order in orders:
			order.db_set("custom_ecommerce_status", NEVER_COUNTED)
		journal = {}
		migration.run_orders(journal, [], [])
		return journal

	def in_the_list(self, order) -> dict:
		with self.set_user(self.shopper):
			[row] = [row for row in build_order_list_view()["orders"] if row["name"] == order.name]
		return row

	def on_its_page(self, order) -> dict:
		with self.set_user(self.shopper):
			return build_order_detail_view(order.name)

	def told(self, order) -> dict:
		page = self.on_its_page(order)
		mine = [["customer", "=", order.customer]]
		with acting_as("client_admin"):
			[row] = get_orders(conditions=mine)["orders"]
			tabs = [tab for tab in ORDER_TABS if get_orders(status=tab, conditions=mine)["total"]]
			state = get_order(order.name)["state"]["key"]
		return {
			"list": self.in_the_list(order)["badge"]["key"],
			"page": page["badge"]["key"],
			"parcels": [parcel["status"] for parcel in page["packages"]],
			"shop": (row["state"]["key"], state),
			"tabs": tabs,
		}

	def test_a_former_order_delivered_without_a_carrier_is_delivered_everywhere(self):
		order = self.make_order()
		self.deliver_at_the_desk(order)
		self.take_over(order)

		self.assertEqual(
			self.told(order),
			{
				"list": "delivered",
				"page": "delivered",
				"parcels": ["delivered"],
				"shop": ("delivered", "delivered"),
				"tabs": ["closed"],
			},
		)

	def test_the_list_gives_the_day_the_page_gives(self):
		order = self.make_order()
		self.deliver_at_the_desk(order)
		self.take_over(order)

		row, page = self.in_the_list(order), self.on_its_page(order)

		self.assertIn("2023", page["packages"][0]["subtitle"])
		self.assertTrue(row["next_step"].startswith(page["packages"][0]["subtitle"]), row["next_step"])

	def test_an_order_sent_since_reads_the_same_in_the_list_as_on_its_page(self):
		"""The takeover changes nothing for who only marked an order as shipped: it is, until somebody says more."""
		by_hand, by_carrier = self.make_order(), self.make_order()
		with acting_as("client_admin"):
			fulfil_order(by_hand.name)
		note = self.deliver_at_the_desk(by_carrier)
		insert_shipment_record(by_carrier.name, "In Transit", note.name)

		for order, parcel, stage in (
			(by_hand, "delivered", "fulfilled"),
			(by_carrier, "fulfilled", "shipped"),
		):
			with self.subTest(stage):
				update_sales_order_ecommerce_status(order.name)
				self.assertEqual(
					self.told(order),
					{
						"list": "shipped",
						"page": "shipped",
						"parcels": [parcel],
						"shop": (stage, stage),
						"tabs": ["shipped"],
					},
				)

	def test_a_parcel_a_carrier_has_is_not_said_delivered_by_the_takeover(self):
		"""Its label was made in the ERP, which names no order on it, or was cancelled to be made again."""
		for status in ("In Transit", "Cancelled", "On Hold"):
			with self.subTest(status):
				order = self.make_order()
				note = self.deliver_at_the_desk(order)
				shipment = insert_shipment_record(order.name, status, note.name)
				frappe.db.set_value("Shipment", shipment, "custom_sales_order", None)
				journal = self.take_over(order)
				self.assertNotIn(note.name, journal["orders"]["notes"])
				self.assertEqual(self.told(order)["tabs"], ["shipped"])

	def test_a_shipment_cancelled_in_the_erp_carries_nothing(self):
		"""The page of the order leaves it aside (packages.read_package_shipments): so does the takeover."""
		order = self.make_order()
		note = self.deliver_at_the_desk(order)
		shipment = insert_shipment_record(order.name, "Draft", note.name)
		for doctype, name in (
			("Shipment", {"name": shipment}),
			("Shipment Delivery Note", {"parent": shipment}),
		):
			frappe.db.set_value(doctype, name, "docstatus", 2)
		self.take_over(order)

		told = self.told(order)
		self.assertEqual((told["list"], told["page"], told["tabs"]), ("delivered", "delivered", ["closed"]))

	def test_a_rollback_leaves_what_the_merchant_said_since(self):
		order = self.make_order()
		note = self.deliver_at_the_desk(order)
		journal = self.take_over(order)
		note.db_set(SAYS, "Fulfilled")
		migration.undo_orders(journal)

		self.assertEqual(frappe.db.get_value("Delivery Note", note.name, SAYS), "Fulfilled")

	def test_the_takeover_speaks_once_of_the_notes_it_found(self):
		"""Run again, it leaves the orders sent since to who sent them, and a rollback clears what it wrote."""
		former, since = self.make_order(), self.make_order()
		note = self.deliver_at_the_desk(former)
		journal = self.take_over(former)
		self.assertIn(note.name, journal["orders"]["notes"])
		with acting_as("client_admin"):
			sent = fulfil_order(since.name)["delivery_note"]
		update_sales_order_ecommerce_status(since.name)

		migration.run_orders(journal, [], [])
		self.assertEqual(self.told(since)["tabs"], ["shipped"])
		migration.undo_orders(journal)

		says = [frappe.db.get_value("Delivery Note", name, SAYS) for name in (note.name, sent)]
		self.assertEqual([word or "" for word in says], ["", ""])

	def test_an_order_undone_by_a_credit_note_stays_cancelled(self):
		"""The ERP closes it, and it stays submitted: nobody takes it for an order to prepare."""
		order = self.make_order()
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()
			invoice.submit()
			credit_note_against_invoice(invoice)
		order.reload().db_set("status", "Closed")
		self.take_over(order)

		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, "custom_ecommerce_status"), "Cancelled"
		)

	def test_an_order_not_shipped_or_shipped_in_part_says_so_after_the_takeover(self):
		waiting, partly = self.make_order(), self.make_order()
		self.deliver_at_the_desk(partly, qty=1)
		self.take_over(waiting, partly)

		self.assertEqual((self.told(waiting)["list"], self.told(waiting)["page"]), ("to_fulfil", "to_fulfil"))
		told = self.told(partly)
		self.assertEqual((told["list"], told["page"]), ("partly_fulfilled", "partly_fulfilled"))
		self.assertEqual(told["tabs"], ["to_ship"])

	def test_an_unpaid_order_of_the_former_shop_is_to_be_paid_then_to_be_shipped(self):
		"""It has no key, and nobody chose how it is paid: with cash on delivery it would be sent unpaid."""
		order = self.make_order()
		order.db_set({"custom_order_access_key": None, "custom_order_access_key_issued_on": None})
		self.take_over(order)
		self.assertEqual(self.told(order)["tabs"], ["unpaid"])

		with acting_as("accountant"):
			entry = get_payment_entry("Sales Order", order.name)
			entry.update({"reference_no": "ZZ-1", "reference_date": DELIVERED_ON})
			entry.insert()
			entry.submit()
		self.assertEqual(self.told(order)["tabs"], ["to_ship"])

	def test_the_filters_of_the_list_count_what_it_says(self):
		delivered, on_its_way, waiting = (self.make_order() for _ in range(3))
		self.deliver_at_the_desk(delivered)
		self.take_over(delivered)
		note = self.deliver_at_the_desk(on_its_way)
		insert_shipment_record(on_its_way.name, "In Transit", note.name)
		update_sales_order_ecommerce_status(on_its_way.name)

		with self.set_user(self.shopper):
			counts = build_order_list_view()["counts"]
			filtered = {
				key: {row["name"] for row in build_order_list_view(status_filter=key)["orders"]}
				for key in ("delivered", "active")
			}

		self.assertEqual((counts["all"], counts["delivered"], counts["active"]), (3, 1, 2))
		self.assertEqual(filtered["delivered"], {delivered.name})
		self.assertEqual(filtered["active"], {on_its_way.name, waiting.name})

	def test_one_note_for_two_orders_tells_each_by_its_own_state(self):
		"""The desk ships two orders in one note: only the one it holds whole is all delivered."""
		whole, partly = self.make_order(), self.make_order()
		note = self.deliver_at_the_desk(whole)
		row = frappe.copy_doc(note.items[0])
		row.update({"parent": note.name, "against_sales_order": partly.name, "qty": 1})
		row.update({"so_detail": partly.items[0].name, "docstatus": 1})
		row.db_insert()
		partly.db_set({"per_delivered": 50})
		partly.items[0].db_set("delivered_qty", 1)
		self.take_over(whole, partly)

		self.assertEqual(self.in_the_list(whole)["badge"]["key"], "delivered")
		self.assertEqual(self.in_the_list(partly)["badge"]["key"], "partly_delivered")

	def test_an_order_taken_at_the_office_is_delivered_too(self):
		"""The buyer's list holds the orders of their company that nobody placed on the shop."""
		order = make_test_sales_order(order_type="Sales")
		frappe.get_doc("User", self.shopper).add_roles("Customer")
		customer = frappe.get_doc("Customer", order.customer)
		customer.append("portal_users", {"user": self.shopper})
		customer.save(ignore_permissions=True)
		self.deliver_at_the_desk(order)
		journal = self.take_over(order)

		badges = (self.in_the_list(order)["badge"], self.on_its_page(order)["badge"])
		self.assertEqual([badge["key"] for badge in badges], ["delivered", "delivered"])
		migration.undo_orders(journal)
		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, "custom_ecommerce_status"), NEVER_COUNTED
		)
