# Copyright (c) 2026, company@bwhstudios.com and Contributors

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.api.admin.fulfilment import record_payment  # //// Neoffice
from commera.api.orders import create_refund_payment_entry, get_sales_order_refund_status
from commera.core import COD_PAYMENT_MODE
from commera.orders.payments import describe_payment
from commera.tests.test_admin_orders import acting_as, make_test_sales_order  # //// Neoffice
from commera.tests.test_cod_invoicing import deliver, make_cod_order
from commera.tests.test_order_refunds import credit_part_of  # //// Neoffice


def make_cod_order_with_fee(cod_charge=25.0):
	sales_order = make_test_sales_order(order_type="Shopping Cart", submit=False, cod_charge=cod_charge)
	sales_order.db_set("custom_ecommerce_payment_mode", COD_PAYMENT_MODE, update_modified=False)
	sales_order.reload().submit()
	return sales_order


# //// Neoffice — delivery books no money: the shop records what the courier brought in.
def deliver_and_collect(sales_order):
	sales_order = deliver(sales_order)
	total = flt(sales_order.rounded_total or sales_order.grand_total)
	with acting_as("client_admin"):
		record_payment(sales_order.name, total, "Cash on delivery")
	return sales_order.reload()


class TestCodRefunds(IntegrationTestCase):
	def test_an_undelivered_cod_order_says_it_is_refundable_after_delivery(self):
		sales_order = make_cod_order()

		status = get_sales_order_refund_status(sales_order.name)

		self.assertFalse(status["can_refund"])
		self.assertIn("delivered", status["reason"])
		with self.assertRaises(frappe.ValidationError):
			create_refund_payment_entry(sales_order.name)

	def test_a_delivered_cod_order_refunds_its_total_with_the_cod_fee_in_cash(self):
		sales_order = deliver_and_collect(make_cod_order_with_fee())  # //// Neoffice
		order_total = flt(sales_order.rounded_total or sales_order.grand_total)

		status = get_sales_order_refund_status(sales_order.name)
		self.assertTrue(status["can_refund"])
		self.assertTrue(status["manual"])
		self.assertEqual(flt(status["refundable_amount"]), order_total)

		refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(sales_order.name))

		receipt = frappe.get_doc(
			"Payment Entry", {"reference_no": sales_order.name, "payment_type": "Receive", "docstatus": 1}
		)
		self.assertEqual(refund.payment_type, "Pay")
		self.assertEqual(refund.mode_of_payment, COD_PAYMENT_MODE)
		self.assertEqual(refund.paid_from, receipt.paid_to)
		self.assertEqual(refund.party, sales_order.customer)
		self.assertEqual(flt(refund.paid_amount), order_total)
		self.assertEqual(describe_payment(sales_order)["key"], "refunded")
		self.assertFalse(get_sales_order_refund_status(sales_order.name)["can_refund"])

	def test_a_partial_cod_refund_leaves_the_balance_refundable(self):
		sales_order = deliver_and_collect(make_cod_order())  # //// Neoffice
		order_total = flt(sales_order.rounded_total or sales_order.grand_total)
		# //// Neoffice — a part goes back against the merchant's credit note.
		credit_part_of(sales_order, 100)

		create_refund_payment_entry(sales_order.name, 100)

		status = get_sales_order_refund_status(sales_order.name)
		self.assertEqual(flt(status["refundable_amount"]), order_total - 100)
		self.assertEqual(describe_payment(sales_order)["key"], "partially_refunded")
		# //// Neoffice — the refusal is the money's, not another one.
		with self.assertRaisesRegex(frappe.ValidationError, "must be between"):
			create_refund_payment_entry(sales_order.name, order_total)
