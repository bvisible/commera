# //// Neoffice — added file (no upstream equivalent)
"""An order that bears the number of a deleted one must not read its money. The shop no longer gives it again by itself
(orders/kept_number.py): here the counter is put back, as it can be by hand."""

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from commera.api.admin.fulfilment import record_payment
from commera.commera_b2b import offline
from commera.commera_b2b.customizations import SALES_ORDER_FIELD
from commera.orders.early_discount import read_given, read_taken
from commera.orders.invoicing import get_order_due
from commera.orders.payments import describe_payment, read_orders_payments_batch
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_a_deleted_order_keeps_its_number import put_the_counter_back
from commera.tests.test_admin_orders import acting_as, make_test_sales_order
from commera.tests.test_early_discount import DiscountCase
from commera.tests.test_swiss_payments import ensure_bank_account


class TestADeletedOrderFreesItsPayments(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		ensure_bank_account()
		self.first = self.make_order()
		self.paid = flt(self.first.rounded_total or self.first.grand_total)

	def make_order(self):
		with acting_as("client_admin"):
			order = make_test_sales_order(order_type="Shopping Cart")
		order.db_set("custom_ecommerce_payment_mode", offline.TRANSFER)
		return order

	def pay(self, order, amount=None):
		"""A transfer set against the order itself, as the accountant books it."""
		entry = get_payment_entry("Sales Order", order.name, party_amount=amount)
		entry.update({"reference_no": frappe.generate_hash(length=10), "reference_date": nowdate()})
		with acting_as("accountant"):
			entry.insert()
			entry.submit()
		return entry

	def cancel(self, order):
		with acting_as("client_admin"):
			frappe.get_doc("Sales Order", order.name).cancel()

	def delete(self, *papers):
		with acting_as("client_admin"):
			for doctype, name in papers:
				frappe.delete_doc(doctype, name)

	def take_the_number_again(self):
		put_the_counter_back(self.first)
		order = self.make_order()
		self.assertEqual(order.name, self.first.name)
		self.assertNotEqual(order.customer, self.first.customer)
		return order

	def read_entry(self, name: str):
		fields = ["docstatus", "party", "unallocated_amount", SALES_ORDER_FIELD]
		return frappe.db.get_value("Payment Entry", name, fields, as_dict=True)

	def read_comments(self, name: str) -> list[str]:
		filters = {"reference_doctype": "Payment Entry", "reference_name": name, "comment_type": "Info"}
		return [
			text for text in frappe.get_all("Comment", filters, pluck="content") if self.first.name in text
		]

	def check_it_owes_everything(self, order):
		self.assertEqual(get_order_due(order), flt(order.rounded_total or order.grand_total))
		self.assertEqual(read_orders_payments_batch([order.name]), {})
		self.assertEqual(describe_payment(order)["key"], "pending")

	def check_the_money_is_still_the_first_customers(self, name: str):
		entry = self.read_entry(name)
		self.assertEqual(
			(entry.docstatus, entry.party, flt(entry.unallocated_amount)), (1, self.first.customer, self.paid)
		)
		self.assertNotEqual(entry[SALES_ORDER_FIELD], self.first.name)

	def test_the_next_order_owes_its_whole_amount(self):
		entry = self.pay(self.first)
		self.assertEqual(self.read_entry(entry.name)[SALES_ORDER_FIELD], self.first.name)
		self.cancel(self.first)
		self.delete(("Sales Order", self.first.name))

		self.check_it_owes_everything(self.take_the_number_again())
		self.check_the_money_is_still_the_first_customers(entry.name)

	def test_an_order_paid_in_the_shop_and_invoiced_does_the_same(self):
		"""Its payment was recorded in Commera, which invoices the order: the merchant undoes and deletes each paper."""
		# As on our sites: by its default, ERPNext keeps an invoice that has ledger entries.
		setting = ("Accounts Settings", "delete_linked_ledger_entries")
		self.addCleanup(frappe.db.set_single_value, *setting, frappe.db.get_single_value(*setting))
		frappe.db.set_single_value(*setting, 1)
		with acting_as("client_admin"):
			record_payment(self.first.name, self.paid, "Bank transfer")
		(name,) = frappe.get_all("Payment Entry", {SALES_ORDER_FIELD: self.first.name}, pluck="name")
		billed = {"sales_order": self.first.name, "docstatus": 1}
		(invoice,) = set(frappe.get_all("Sales Invoice Item", billed, pluck="parent"))
		with acting_as("client_admin"):
			frappe.get_doc("Sales Invoice", invoice).cancel()
		self.cancel(self.first)
		self.delete(("Sales Invoice", invoice), ("Sales Order", self.first.name))

		self.check_it_owes_everything(self.take_the_number_again())
		self.check_the_money_is_still_the_first_customers(name)

	def test_the_payment_says_which_order_it_was_for(self):
		entry = self.pay(self.first)
		self.cancel(self.first)
		self.assertEqual(self.read_comments(entry.name), [])

		self.delete(("Sales Order", self.first.name))

		self.assertEqual(len(self.read_comments(entry.name)), 1)

	def test_each_payment_of_the_order_forgets_it_the_refund_too(self):
		receipts = [self.pay(self.first, self.paid - 1), self.pay(self.first, 1)]
		self.cancel(self.first)
		with acting_as("client_admin"):
			create_refund_payment_entry(self.first.name)
		named = frappe.get_all("Payment Entry", {SALES_ORDER_FIELD: self.first.name}, pluck="name")
		self.assertEqual(len(named), 3)
		self.assertLess({entry.name for entry in receipts}, set(named))

		self.delete(("Sales Order", self.first.name))

		self.assertNotIn(self.first.name, [self.read_entry(name)[SALES_ORDER_FIELD] for name in named])
		self.assertEqual([len(self.read_comments(name)) for name in named], [1] * 3)
		self.check_it_owes_everything(self.take_the_number_again())

	def test_the_payment_of_another_order_is_left_alone(self):
		kept = self.make_order()
		entry = self.pay(kept)
		self.cancel(self.first)

		self.delete(("Sales Order", self.first.name))

		self.assertEqual(self.read_entry(entry.name)[SALES_ORDER_FIELD], kept.name)
		self.assertEqual(self.read_comments(entry.name), [])
		self.assertEqual(get_order_due(kept), 0)

	def test_another_order_of_the_same_customer_is_still_given_back(self):
		"""The money of the deleted order is no reason to refuse: it says which order it came for."""
		other = self.make_order()
		other.db_set("customer", self.first.customer)
		other = frappe.get_doc("Sales Order", other.name)
		self.pay(other)
		self.pay(self.first)
		self.cancel(self.first)
		self.delete(("Sales Order", self.first.name))

		self.cancel(other)
		with acting_as("client_admin"):
			create_refund_payment_entry(other.name)

		self.assertEqual(
			frappe.db.count("Payment Entry", {SALES_ORDER_FIELD: other.name, "payment_type": "Pay"}), 1
		)

	def test_the_payment_of_a_deleted_order_can_still_be_cancelled(self):
		entry = self.pay(self.first)
		self.cancel(self.first)
		self.delete(("Sales Order", self.first.name))

		with acting_as("accountant"):
			frappe.get_doc("Payment Entry", entry.name).cancel()

		self.assertEqual(self.read_entry(entry.name).docstatus, 2)

	def test_two_orders_deleted_in_a_row_under_the_same_number(self):
		paid = [self.pay(self.first)]
		self.cancel(self.first)
		self.delete(("Sales Order", self.first.name))
		second = self.take_the_number_again()
		paid.append(self.pay(second))
		self.cancel(second)
		self.delete(("Sales Order", second.name))

		self.check_it_owes_everything(self.take_the_number_again())
		self.assertEqual([len(self.read_comments(entry.name)) for entry in paid], [1, 1])
		self.assertEqual(
			[self.read_entry(entry.name).party for entry in paid], [self.first.customer, second.customer]
		)


class TestTheDiscountOfADeletedOrder(DiscountCase):
	def test_the_next_order_is_not_given_it(self):
		"""Less 2 % settled the first one in time. ERPNext leaves the discount on the payment: it is nobody's any more."""
		total = flt(self.order.rounded_total or self.order.grand_total)
		entry = get_payment_entry("Sales Order", self.order.name, reference_date=nowdate())
		entry.update({"reference_no": frappe.generate_hash(length=10), "reference_date": nowdate()})
		with acting_as("accountant"):
			entry.insert()
			entry.submit()
		self.assertGreater(entry.deductions[0].amount, 0)
		self.assertLess(entry.paid_amount, total)
		with acting_as("client_admin"):
			frappe.get_doc("Sales Order", self.order.name).cancel()
			frappe.delete_doc("Sales Order", self.order.name)
		put_the_counter_back(self.order)

		with acting_as("client_admin"):
			order = self.make_order()

		self.assertEqual(order.name, self.order.name)
		self.assertEqual(get_order_due(order), total)
		self.assertEqual(read_taken([order.name]), {})
		self.assertNotIn(("Sales Order", order.name), read_given([entry.name])[entry.name].papers)
