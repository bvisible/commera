# //// Neoffice — added file (no upstream equivalent). A cart a discount code took to nothing (commera_b2b).
"""No gateway can charge CHF 0: such a cart has one way to pay, the order itself, placed and billed at nothing."""

import frappe
from frappe.utils.data import flt

from commera.api.admin.orders import is_awaiting_payment
from commera.checkout.payments import open_checkout
from commera.commera_b2b.offline import (
	FREE,
	get_payment_detail,
	is_free,
	place_offline_order,
	remember_offline_choice,
)
from commera.migrate import add_payment_mode, create_payment_modes
from commera.orders.payments import describe_payment
from commera.shop_themes.orders_view import build_order_detail_view
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_offline_payments import OfflineCase


class FreeOrderCase(OfflineCase):
	"""A signed-in buyer whose cart costs something, and the mode of payment of the free order."""

	def setUp(self):
		super().setUp()
		add_payment_mode(FREE, "General")

	def offered_to_the_buyer(self) -> list[str]:
		frappe.set_user(self.shopper)
		return self.offered(frappe.get_doc("Quotation", self.quotation.name))


class FreeCartCase(FreeOrderCase):
	"""The same buyer, whose cart costs nothing."""

	def setUp(self):
		super().setUp()
		filters = {"item_code": self.item_code, "price_list": hooks.PRICE_LIST}
		frappe.db.set_value("Item Price", filters, "price_list_rate", 0)
		self.quotation = self.create_cart_quotation()


class TestCartThatCostsSomething(FreeOrderCase):
	def test_a_cart_with_something_to_charge_is_not_free(self):
		self.assertFalse(is_free(self.quotation))
		self.assertNotIn(FREE, self.offered_to_the_buyer())

	def test_an_empty_cart_is_not_a_free_one(self):
		self.quotation.set("items", [])

		self.assertFalse(is_free(self.quotation))

	def test_the_order_line_of_the_e_mail_says_nothing_is_due(self):
		self.assertEqual(get_payment_detail(FREE), "No payment due")

	def test_the_migration_creates_the_mode_of_payment_of_the_free_order(self):
		frappe.delete_doc("Mode of Payment", FREE, force=True)

		create_payment_modes()

		self.assertTrue(frappe.db.exists("Mode of Payment", FREE))

	def test_a_cart_that_costs_something_cannot_be_ordered_as_a_free_one(self):
		frappe.set_user(self.shopper)

		with self.assertRaises(frappe.ValidationError):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), FREE)

	def test_a_choice_forged_to_the_free_order_on_a_cart_that_costs_something_places_nothing(self):
		remember_offline_choice(frappe.get_doc("Quotation", self.quotation.name), FREE)
		frappe.set_user(self.shopper)

		with self.assertRaises(frappe.ValidationError) as refused:
			place_offline_order(self.quotation.name, FREE)

		frappe.set_user("Administrator")
		self.assertIn("not available for your order", str(refused.exception))
		self.assertEqual(self.submitted_sales_orders(self.quotation.name), [])


class TestFreeCart(FreeCartCase):
	def test_a_cart_with_nothing_to_charge_has_the_free_order_as_its_only_way_to_pay(self):
		self.assertTrue(is_free(self.quotation))
		self.assertEqual(self.offered_to_the_buyer(), [FREE])

	def test_a_cart_the_rounding_takes_to_nothing_but_invoices_for_cents_is_not_free(self):
		self.quotation.grand_total = 0.02
		self.quotation.rounded_total = 0

		self.assertFalse(is_free(self.quotation))


class TestFreeOrderPlaced(FreeCartCase):
	def invoice_of(self, order) -> str | None:
		filters = {"sales_order": order.name, "docstatus": 1}
		return frappe.db.get_value("Sales Invoice Item", filters, "parent")

	def test_the_buyer_places_it_and_it_is_billed_at_nothing_with_no_payment_entry(self):
		_result, order = self.check_out(FREE)

		self.assertEqual(order.custom_ecommerce_payment_mode, FREE)
		self.assertEqual(flt(order.grand_total), 0)
		invoice = self.invoice_of(order)
		self.assertTrue(invoice)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice, "outstanding_amount")), 0)
		self.assertFalse(frappe.db.exists("Payment Entry Reference", {"reference_name": invoice}))

	def test_the_buyers_order_says_no_payment_is_due_never_that_it_was_paid(self):
		_result, order = self.check_out(FREE)
		frappe.set_user(self.shopper)

		summary = build_order_detail_view(order.name)["payment_summary"]

		self.assertTrue(summary["nothing_due"])
		self.assertEqual(summary["label"], "No payment due")

	def test_an_order_taken_to_nothing_owes_nothing_and_is_not_waiting_for_its_money(self):
		_result, order = self.check_out(FREE)

		state = describe_payment(order)

		self.assertEqual((state["key"], state["label"]), ("paid", "No payment due"))
		sales_order = frappe.qb.DocType("Sales Order")
		waiting = (
			frappe.qb.from_(sales_order).select(sales_order.name).where(is_awaiting_payment(sales_order))
		)
		self.assertNotIn(order.name, [row[0] for row in waiting.run()])
