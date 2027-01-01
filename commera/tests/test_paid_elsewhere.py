# //// Neoffice — added file (no upstream equivalent)
"""The list of customers, its sort, its filters and its Repeat tab count a customer's money as the customer's page does."""

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_years, getdate

from commera.api.admin.customers import get_customer, get_customers
from commera.api.admin.orders import get_customer_summary, get_orders
from commera.orders.invoicing import create_sales_invoice
from commera.platform.compat import make_sales_invoice, make_sales_return
from commera.refunds import settle
from commera.tests import test_admin_customers as customers
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_customers import CASH_ACCOUNT, GATEWAY, ITEM_RATE, make_webshop_order, pay_for
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_money_to_give_back import reconcile


class TestPaidElsewhere(IntegrationTestCase):
	# The module is imported, not its class: that one would be played here a second time.
	setUp = customers.TestCustomerSpent.setUp

	def read_both(self) -> tuple[dict, dict]:
		"""The customer's page, and the list's row, whose money is the same whichever way the list reads it."""
		name = frappe.db.get_value("Customer", self.customer, "customer_name")
		[row] = get_customers(search=name)["customers"]
		[by_spent] = get_customers(search=name, sort_by="spent")["customers"]
		self.assertAlmostEqual(row["spent"], by_spent["spent"])
		profile = get_customer(self.customer)
		self.assertAlmostEqual(row["spent"], profile["spent"])
		self.assertAlmostEqual(get_customer_summary(self.customer)["spent"], profile["spent"])
		self.assertEqual(row["orders"], profile["orders"])
		repeats = get_customers(search=name, tab="repeat")["total"]
		self.assertEqual(repeats, int(profile["paid_orders"] >= 2))
		return profile, row

	def pay_ahead(self, order, amount=None):
		"""As the customer's account does before the order is billed: the payment names the order."""
		with acting_as("accountant"):
			entry = get_payment_entry(
				"Sales Order", order.name, party_amount=amount, bank_account=CASH_ACCOUNT
			)
			entry.reference_no = f"zz_ahead_{frappe.generate_hash(length=10)}"
			entry.reference_date = getdate()
			entry.insert()
			entry.submit()
		return entry

	def test_money_paid_on_the_order_before_its_invoice_is_spent(self):
		order = make_webshop_order(self.customer, self.item_code, qty=2, submit=True, payment_mode=GATEWAY)
		self.assertEqual(self.unpaid_orders(), [order.name])
		pay_for(make_webshop_order(self.customer, self.item_code, submit=True))
		self.pay_ahead(order, ITEM_RATE / 2)
		self.assertEqual(self.unpaid_orders(), [order.name], "a deposit does not pay the order")
		self.pay_ahead(order, ITEM_RATE * 1.5)

		profile, _row = self.read_both()
		self.assertAlmostEqual(profile["spent"], ITEM_RATE * 3)
		self.assertEqual(profile["paid_orders"], 2)
		self.assertAlmostEqual(profile["average_order"], ITEM_RATE * 1.5)
		self.assertEqual(self.unpaid_orders(), [], "paid, and still asked for")

	def test_a_part_refunded_and_reconciled_is_spent_as_before(self):
		"""ERPNext takes the refund off the receipt: the order read as half paid, and the refund was taken off a second time."""
		order = make_webshop_order(self.customer, self.item_code, qty=2, submit=True, payment_mode=GATEWAY)
		receipt = self.pay_ahead(order)
		with acting_as("client_admin"):
			refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(order.name, ITEM_RATE / 2))
		self.assertAlmostEqual(self.read_both()[0]["spent"], ITEM_RATE * 1.5)
		self.assertEqual(self.unpaid_orders(), [])

		reconcile(receipt, refund, self.customer, receipt.paid_from)

		self.assertAlmostEqual(self.read_both()[0]["spent"], ITEM_RATE * 1.5)
		self.assertEqual(self.unpaid_orders(), [])

	def test_the_money_moved_to_the_invoice_is_counted_once(self):
		order = make_webshop_order(self.customer, self.item_code, qty=2, submit=True, payment_mode=GATEWAY)
		self.pay_ahead(order, ITEM_RATE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.allocate_advances_automatically = 1
			invoice.insert()
			invoice.submit()
		self.assertAlmostEqual(invoice.outstanding_amount, ITEM_RATE)

		self.assertAlmostEqual(self.read_both()[0]["spent"], ITEM_RATE)

	def test_a_payment_taken_off_a_cancelled_invoice_is_still_the_orders(self):
		order = pay_for(make_webshop_order(self.customer, self.item_code, qty=2, submit=True))
		pay_for(make_webshop_order(self.customer, self.item_code, submit=True))
		self.assertAlmostEqual(self.read_both()[0]["spent"], ITEM_RATE * 3)
		bill = frappe.db.get_value(
			"Sales Invoice Item", {"sales_order": order.name, "docstatus": 1}, "parent"
		)
		with acting_as("head_accountant"):
			frappe.get_doc("Sales Invoice", bill).cancel()

		profile, _row = self.read_both()
		self.assertAlmostEqual(profile["spent"], ITEM_RATE * 3)
		self.assertEqual(profile["paid_orders"], 2)
		self.assertAlmostEqual(profile["average_order"], ITEM_RATE * 1.5)
		self.assertEqual(self.unpaid_orders(), [], "paid, and still asked for")

	def unpaid_orders(self) -> list:
		page = get_orders(status="unpaid", conditions=[["customer", "=", self.customer]])
		return [row["name"] for row in page["orders"]]

	def test_an_order_a_credit_note_cancelled_counts_nowhere(self):
		pay_for(make_webshop_order(self.customer, self.item_code, submit=True))
		cancelled = pay_for(make_webshop_order(self.customer, self.item_code, qty=5, submit=True))
		cancelled.db_set({"custom_ecommerce_status": "Cancelled", "status": "Closed"})

		profile, _row = self.read_both()
		self.assertEqual((profile["orders"], profile["cancelled_orders"], profile["paid_orders"]), (1, 1, 1))
		self.assertAlmostEqual(profile["average_order"], ITEM_RATE)
		self.assertAlmostEqual(profile["bought_this_year"], ITEM_RATE)

	def test_a_bill_credited_to_be_written_again_takes_nothing_off(self):
		order = make_webshop_order(self.customer, self.item_code, qty=2, submit=True, payment_mode=GATEWAY)
		bill = create_sales_invoice(order, GATEWAY, 0, None)
		with acting_as("accountant"):
			note = make_sales_return(bill.name)
			note.update_billed_amount_in_sales_order = 1
			note.insert()
			note.submit()
		settle(bill.name, note.name)
		with acting_as("accountant"):
			again = make_sales_invoice(order.name)
			again.insert()
			again.submit()
			receipt = get_payment_entry("Sales Invoice", again.name, bank_account=CASH_ACCOUNT)
			receipt.reference_no = f"zz_again_{frappe.generate_hash(length=10)}"
			receipt.reference_date = getdate()
			receipt.insert()
			receipt.submit()

		profile, _row = self.read_both()
		self.assertAlmostEqual(profile["spent"], ITEM_RATE * 2)
		self.assertAlmostEqual(profile["bought_this_year"], ITEM_RATE * 2)

	def test_goods_back_before_they_were_paid_were_not_bought(self):
		order = make_webshop_order(self.customer, self.item_code, qty=3, submit=True, payment_mode=GATEWAY)
		bill = create_sales_invoice(order, GATEWAY, 0, None)
		note = make_sales_return(bill.name)
		note.items[0].qty = -1
		with acting_as("accountant"):
			note.insert()
			note.submit()
		settle(bill.name, note.name)

		profile, _row = self.read_both()
		self.assertAlmostEqual(profile["bought_this_year"], ITEM_RATE * 2)
		self.assertEqual(profile["payment_pending_orders"], 1)

	def test_an_order_paid_with_the_credit_of_another_sale_was_bought(self):
		"""The credit kept from last year's return pays this year's order: it is money, not goods that came back."""
		returned = pay_for(make_webshop_order(self.customer, self.item_code, qty=2, submit=True))
		bill = frappe.db.get_value(
			"Sales Invoice Item", {"sales_order": returned.name, "docstatus": 1}, "parent"
		)
		note = make_sales_return(bill)
		with acting_as("accountant"):
			note.update_outstanding_for_self = 1
			note.insert()
			note.submit()
		returned.db_set("transaction_date", add_years(returned.transaction_date, -1))
		order = make_webshop_order(self.customer, self.item_code, qty=2, submit=True, payment_mode=GATEWAY)
		with acting_as("accountant"):
			again = create_sales_invoice(order, GATEWAY, 0, None)
			settle(again.name, note.name)
		self.assertAlmostEqual(frappe.db.get_value("Sales Invoice", again.name, "outstanding_amount"), 0)

		self.assertAlmostEqual(get_customer(self.customer)["bought_this_year"], ITEM_RATE * 2)
