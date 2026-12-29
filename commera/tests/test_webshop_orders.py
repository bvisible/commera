# //// Neoffice — added file (no upstream equivalent): the orders already placed on the old shop.
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import now

from commera.api.admin.orders import get_orders, is_webshop_order
from commera.commera_ecommerce.customizations import CUSTOM_FIELDS
from commera.order_access import get_shopper_order_condition

# //// Neoffice — our M1-M5 test lives in test_webshop_catalog_migration.py (upstream owns test_webshop_migration.py).
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import migration

SHOPPER = "zz-old-shopper@example.com"
LONG_AGO = "2020-01-01 10:00:00"


class OrderCase(MigrationCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# The webshop brings this field to Quotation; a bench without it gets a stand-in.
		if not frappe.get_meta("Quotation").has_field("guest_session_id"):
			create_custom_fields(
				{"Quotation": [{"fieldname": "guest_session_id", "fieldtype": "Data", "label": "Guest"}]}
			)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.suffix = frappe.generate_hash(length=8)

	def insert_row(self, values, name):
		doc = frappe.get_doc(values)
		doc.name = name
		doc.db_insert()
		return name

	def insert_order(self, name, docstatus=1, order_type="Shopping Cart", mode="COD", **values):
		created = values.pop("created", LONG_AGO)
		name = f"{name}-{self.suffix}"
		quotation = values.pop("quotation", None)
		self.insert_row(
			{
				"doctype": "Sales Order",
				"docstatus": docstatus,
				"order_type": order_type,
				"custom_ecommerce_payment_mode": mode,
				"custom_ecommerce_status": "Waiting for Approval",
				"transaction_date": "2020-01-01",
				"creation": created,
				"modified": created,
				**values,
			},
			name,
		)
		self.insert_row(
			{
				"doctype": "Sales Order Item",
				"parent": name,
				"parenttype": "Sales Order",
				"parentfield": "items",
				"item_code": self.plain,
				"qty": 1,
				"prevdoc_docname": quotation,
			},
			frappe.generate_hash(length=10),
		)
		return name

	def order(self, name):
		return frappe.db.get_value(
			"Sales Order",
			name,
			["custom_ecommerce_status", "custom_ecommerce_payment_mode", "modified"],
			as_dict=True,
		)


class TestPastOrders(OrderCase):
	def test_each_past_shop_order_gets_its_status_and_nothing_else_moves(self):
		done = self.insert_order("ZZ-DONE")
		cancelled = self.insert_order("ZZ-GONE", docstatus=2)
		pending = self.insert_order("PENDING-ZZ", docstatus=0)
		other = self.insert_order("ZZ-B2B", order_type="Sales")
		draft = self.insert_order("ZZ-B2B-DRAFT", docstatus=0, order_type="Sales")
		before = frappe.db.count("Email Queue")

		with (
			# //// Neoffice — the status recompute moved to commera.orders.status, with its two collaborators.
			patch("commera.orders.status.fire_status_events") as events,
			patch("commera.orders.status.invoice_cod_order") as invoice,
		):
			self.run_migration("orders")

		self.assertEqual(self.order(done).custom_ecommerce_status, "Order Received")
		self.assertEqual(self.order(cancelled).custom_ecommerce_status, "Cancelled")
		self.assertEqual(self.order(pending).custom_ecommerce_status, "Waiting for Approval")
		# its customer reads it in the account, where nothing else would say that it is delivered
		self.assertEqual(self.order(other).custom_ecommerce_status, "Order Received")
		self.assertEqual(self.order(draft).custom_ecommerce_status, "Waiting for Approval")
		self.assertEqual(str(self.order(done).modified), LONG_AGO)
		events.assert_not_called()
		invoice.assert_not_called()
		self.assertEqual(frappe.db.count("Email Queue"), before)

	def test_the_cash_on_delivery_the_new_column_gave_old_orders_is_blanked(self):
		old = self.insert_order("ZZ-OLD")
		old_other = self.insert_order("ZZ-OLDB2B", order_type="Sales")
		chosen = self.insert_order("ZZ-CARD", mode="Cash")
		# //// Neoffice — an order of this shop carries the key of its link from its first minute; one without it is the former shop's.
		ours = self.insert_order(
			"ZZ-NEW",
			created=now(),
			custom_order_access_key=frappe.generate_hash(length=32),
			custom_order_access_key_issued_on=now(),
		)

		self.run_migration("orders")

		self.assertFalse(self.order(old).custom_ecommerce_payment_mode)
		self.assertFalse(self.order(old_other).custom_ecommerce_payment_mode)
		self.assertEqual(self.order(chosen).custom_ecommerce_payment_mode, "Cash")
		self.assertEqual(self.order(ours).custom_ecommerce_payment_mode, "COD")

	def test_a_guest_order_can_be_found_again_by_the_one_who_placed_it(self):
		guest = self.insert_row(
			{"doctype": "Quotation", "docstatus": 1, "guest_session_id": "old-cookie"},
			f"ZZ-QTN-G-{self.suffix}",
		)
		member = self.insert_row({"doctype": "Quotation", "docstatus": 1}, f"ZZ-QTN-M-{self.suffix}")
		self.insert_order("ZZ-GUEST", quotation=guest, contact_email=SHOPPER)
		self.insert_order("ZZ-MEMBER", quotation=member)

		self.run_migration("orders")

		key = frappe.db.get_value("Quotation", guest, "custom_guest_cart_key")
		self.assertTrue(key)
		self.assertNotEqual(key, "old-cookie")
		self.assertFalse(frappe.db.get_value("Quotation", member, "custom_guest_cart_key"))

	def test_rolling_back_gives_the_orders_back_as_they_were(self):
		guest = self.insert_row(
			{"doctype": "Quotation", "docstatus": 1, "guest_session_id": "old-cookie"},
			f"ZZ-QTN-R-{self.suffix}",
		)
		done = self.insert_order("ZZ-BACK", quotation=guest)
		self.run_migration("orders")
		self.run_migration("orders")
		self.assertEqual(self.order(done).custom_ecommerce_status, "Order Received")

		migration.rollback(["orders"])

		self.assertEqual(self.order(done).custom_ecommerce_status, "Waiting for Approval")
		self.assertEqual(self.order(done).custom_ecommerce_payment_mode, "COD")
		self.assertFalse(frappe.db.get_value("Quotation", guest, "custom_guest_cart_key"))


class TestPlaceholdersAreNotOrders(OrderCase):
	"""`PENDING-<cart>` is the draft the old shop raised a card payment on, not something bought."""

	def test_a_placeholder_is_neither_a_sale_nor_the_shoppers_order(self):
		placeholder = self.insert_order("PENDING-ZZ", docstatus=0, owner=SHOPPER)
		real = self.insert_order("ZZ-REAL", owner=SHOPPER)
		sales_order = frappe.qb.DocType("Sales Order")
		names = [placeholder, real]

		def found(condition):
			query = frappe.qb.from_(sales_order).select(sales_order.name)
			return query.where(condition & sales_order.name.isin(names)).run(pluck=True)

		self.assertEqual(found(is_webshop_order(sales_order)), [real])
		self.assertEqual(found(get_shopper_order_condition(SHOPPER)), [real])

	def test_the_orders_screen_leaves_a_placeholder_out(self):
		self.insert_order("PENDING-ZZ", docstatus=0)
		real = self.insert_order("ZZ-REAL")

		screen = get_orders(search=self.suffix)

		self.assertEqual([row["name"] for row in screen["orders"]], [real])
		self.assertEqual(screen["total"], 1)

	def test_the_column_claims_no_order_already_there(self):
		[field] = [
			field
			for field in CUSTOM_FIELDS["Sales Order"]
			if field["fieldname"] == "custom_ecommerce_payment_mode"
		]

		self.assertEqual(field.get("default"), "")
