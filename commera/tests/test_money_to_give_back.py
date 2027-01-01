# //// Neoffice — added file (no upstream equivalent)
"""A cancelled order that holds money says so on its page and on the merchant's home, until it is given back."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from commera.api.admin.fulfilment import record_payment
from commera.api.admin.orders import get_overview
from commera.api.admin.refunds import get_sales_order_refund_status
from commera.api.storefront import orders
from commera.commera_b2b import offline
from commera.commera_b2b.customizations import SALES_ORDER_FIELD
from commera.orders import money_to_give_back
from commera.platform.compat import make_sales_invoice
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_orders import acting_as, make_test_sales_order
from commera.tests.test_order_access import make_website_user
from commera.tests.test_swiss_payments import ensure_bank_account


def reconcile(receipt, payout, customer: str, account: str) -> None:
	"""Sets one against the other in ERPNext's Payment Reconciliation, as an accountant does."""
	tool = frappe.get_doc("Payment Reconciliation")
	tool.update({"company": receipt.company, "party_type": "Customer", "party": customer})
	tool.receivable_payable_account = account
	tool.get_unreconciled_entries()
	payments = [row.as_dict() for row in tool.payments if row.reference_name == receipt.name]
	invoices = [row.as_dict() for row in tool.invoices if row.invoice_number == payout.name]
	if not (payments and invoices):
		raise AssertionError("ERPNext offers the two entries to each other")
	tool.allocate_entries(frappe._dict({"payments": payments, "invoices": invoices}))
	tool.reconcile()


class TestMoneyToGiveBack(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		ensure_bank_account()
		self.shopper = make_website_user()
		self.order = self.make_order()
		self.paid = flt(self.order.rounded_total or self.order.grand_total)

	def make_order(self):
		order = make_test_sales_order(order_type="Shopping Cart")
		order.db_set({"owner": self.shopper, "custom_ecommerce_payment_mode": offline.TRANSFER})
		return order

	def cancel(self, order=None):
		frappe.set_user(self.shopper)
		orders.cancel_order((order or self.order).name)
		frappe.set_user("Administrator")

	def read_page(self) -> float:
		with acting_as("client_admin"):
			return get_sales_order_refund_status(self.order.name).get("to_give_back", 0)

	def read_home(self) -> list[dict]:
		with acting_as("client_admin"), patch.object(money_to_give_back, "SHOWN", 1000):
			told = get_overview()["to_give_back"]["orders"]
		return [row for row in told if row["name"] == self.order.name]

	def give_back(self):
		with acting_as("client_admin"):
			create_refund_payment_entry(self.order.name)

	def test_it_is_said_until_the_money_is_given_back(self):
		"""Its payment was recorded in Commera, which invoices the order: a credit note undoes it."""
		with acting_as("client_admin"):
			record_payment(self.order.name, self.paid, "Bank transfer")
		self.assertEqual((self.read_page(), self.read_home()), (0, []), "nobody cancelled it")

		self.cancel()

		self.assertEqual(self.read_page(), self.paid)
		(told,) = self.read_home()
		self.assertEqual(
			(told["amount"], told["currency"], told["customer"]),
			(self.paid, self.order.currency, self.order.customer_name),
		)

		self.give_back()
		self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def test_an_order_paid_and_never_invoiced_says_it_too(self):
		self.pay_without_an_invoice()
		self.cancel()

		self.assertEqual(frappe.db.get_value("Sales Order", self.order.name, "docstatus"), 2)
		self.assertEqual(self.read_page(), self.paid)
		self.assertEqual([row["amount"] for row in self.read_home()], [self.paid])

		self.give_back()
		self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def pay_without_an_invoice(self, amount=None, excess=0):
		entry = get_payment_entry("Sales Order", self.order.name, party_amount=amount)
		if excess:
			entry.paid_amount = entry.received_amount = entry.paid_amount + excess
		entry.update({"reference_no": frappe.generate_hash(length=10), "reference_date": nowdate()})
		with acting_as("accountant"):
			entry.insert()
			entry.submit()
		return entry

	def test_two_payments_are_given_back_one_after_the_other(self):
		with acting_as("client_admin"):
			record_payment(self.order.name, self.paid - 1, "Bank transfer")
			record_payment(self.order.name, 1, "Cash")
		self.cancel()
		self.assertEqual(self.read_page(), self.paid)

		self.give_back()
		left = self.read_page()
		self.assertIn(left, (1, self.paid - 1))
		self.assertEqual([row["amount"] for row in self.read_home()], [left])

		self.give_back()
		self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def test_an_order_written_again_owes_nothing(self):
		"""The desk cancels an order to amend it: its money is for the new one."""
		self.pay_without_an_invoice()
		self.cancel()
		self.write_again(self.order)

		self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def test_an_order_written_again_twice_owes_nothing_either(self):
		self.pay_without_an_invoice()
		self.cancel()
		again = self.write_again(self.order)
		again.db_set("docstatus", 2)
		self.assertEqual(self.read_page(), self.paid, "nobody carries it any more")

		self.write_again(again)

		self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def write_again(self, order):
		again = frappe.copy_doc(order)
		again.update({"amended_from": order.name, "custom_ecommerce_payment_mode": None, "docstatus": 0})
		with acting_as("client_admin"):
			return again.insert()

	def test_what_was_paid_in_excess_goes_back_too(self):
		self.pay_without_an_invoice(excess=20)
		self.cancel()
		self.assertEqual(self.read_page(), self.paid + 20)

		self.give_back()

		self.assertEqual((self.read_page(), self.read_home()), (0, []))
		out = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: self.order.name}
		self.assertEqual(frappe.get_all("Payment Entry", out, pluck="paid_amount"), [self.paid + 20])

	def test_a_payout_written_in_the_erp_is_named_not_paid_twice(self):
		"""The accountant's entry names no order: Refund refuses until it is reconciled, so the page says which one it is."""
		receipt = self.pay_without_an_invoice()
		self.cancel()
		payout = self.pay_out_in_the_erp(receipt)

		with acting_as("client_admin"):
			status = get_sales_order_refund_status(self.order.name)
		self.assertEqual((status["to_give_back"], status["perhaps_given_back"]), (self.paid, payout.name))

		self.reconcile(receipt, payout)
		self.assertEqual((self.read_page(), self.read_home()), (0, []))
		candidates = [row.name for row in money_to_give_back.find_with_a_payment()]
		self.assertNotIn(self.order.name, candidates, "it would take the place of one that owes money")

	def test_a_receipt_reconciled_with_its_payout_hides_no_other(self):
		first = self.pay_without_an_invoice(self.paid - 1)
		self.pay_without_an_invoice(1)
		self.cancel()
		payout = self.pay_out_in_the_erp(first)
		self.reconcile(first, payout)

		self.assertEqual(self.read_page(), 1)
		self.assertEqual([row["amount"] for row in self.read_home()], [1])
		self.give_back_the_rest()

	def give_back_the_rest(self):
		"""No entry is doubted any more, and Refund does what the page asks."""
		with acting_as("client_admin"):
			self.assertFalse(get_sales_order_refund_status(self.order.name)["perhaps_given_back"])
		self.give_back()
		self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def test_a_part_given_back_in_the_erp_and_reconciled_leaves_the_rest(self):
		receipt = self.pay_without_an_invoice()
		self.cancel()
		self.reconcile(receipt, self.pay_out_in_the_erp(receipt, self.paid - 1))

		self.assertEqual(self.read_page(), 1)
		self.assertEqual([row["amount"] for row in self.read_home()], [1])
		self.give_back_the_rest()

	def test_a_refund_the_accountant_reconciles_hides_no_other_payment(self):
		"""ERPNext takes the receipt down to nothing and leaves the refund whole: 60 and 40 received, 60 given back, 40 due."""
		receipts = {
			entry.paid_amount: entry for entry in map(self.pay_without_an_invoice, (self.paid - 1, 1))
		}
		self.cancel()
		self.give_back()
		out = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: self.order.name}
		refund = frappe.get_doc("Payment Entry", out)
		left = self.paid - refund.paid_amount

		self.reconcile(receipts[refund.paid_amount], refund)

		self.assertEqual(self.read_page(), left)
		self.assertEqual([row["amount"] for row in self.read_home()], [left])
		self.give_back_the_rest()

	def test_a_payout_written_as_a_journal_entry_is_named_too(self):
		receipt = self.pay_without_an_invoice()
		self.cancel()
		journal = self.pay_out_by_journal(receipt, self.paid - 1)

		with acting_as("client_admin"):
			status = get_sales_order_refund_status(self.order.name)
		self.assertEqual((status["to_give_back"], status["perhaps_given_back"]), (self.paid, journal.name))

		self.reconcile(receipt, journal)
		self.assertEqual(self.read_page(), 1)
		self.give_back_the_rest()

	def pay_out_by_journal(self, receipt, amount):
		journal = frappe.new_doc("Journal Entry")
		journal.update(
			{"company": receipt.company, "posting_date": nowdate(), "voucher_type": "Journal Entry"}
		)
		cost_center = frappe.get_cached_value("Company", receipt.company, "cost_center")
		party = {"party_type": "Customer", "party": receipt.party}
		for account, column, more in (
			(receipt.paid_from, "debit_in_account_currency", party),
			(receipt.paid_to, "credit_in_account_currency", {}),
		):
			row = {"account": account, column: amount, "cost_center": cost_center, **more}
			journal.append("accounts", row)
		with acting_as("accountant"):
			journal.insert()
			journal.submit()
		return journal

	def test_a_payout_reconciled_with_the_credit_note_leaves_the_rest(self):
		"""An invoiced order: ERPNext sets the payout against the note in a journal entry of its own, and writes nothing on either."""
		for pay_out in (self.pay_out_in_the_erp, self.pay_out_by_journal):
			with self.subTest(pay_out.__name__):
				self.order = self.make_order()
				with acting_as("client_admin"):
					record_payment(self.order.name, self.paid, "Bank transfer")
				receipt = frappe.get_doc(
					"Payment Entry", {"payment_type": "Receive", SALES_ORDER_FIELD: self.order.name}
				)
				self.cancel()
				note = frappe.db.get_value(
					"Sales Invoice Item", {"sales_order": self.order.name, "qty": ["<", 0]}, "parent"
				)
				self.reconcile(
					frappe.get_doc("Sales Invoice", note), pay_out(receipt, self.paid - 1), receipt.paid_from
				)

				self.assertEqual(self.read_page(), 1)
				self.assertEqual([row["amount"] for row in self.read_home()], [1])
				self.give_back_the_rest()

	def test_a_payout_that_quotes_the_receipt_s_reference_is_counted_once(self):
		"""The page already counts it as a refund of that receipt."""
		receipt = self.pay_without_an_invoice()
		self.cancel()
		payout = self.pay_out_in_the_erp(receipt, self.paid - 1, receipt.reference_no)
		self.assertEqual(self.read_page(), 1)

		self.reconcile(receipt, payout)

		self.assertEqual(self.read_page(), 1)
		self.assertEqual([row["amount"] for row in self.read_home()], [1])
		self.give_back_the_rest()

	def test_a_part_refunded_and_reconciled_is_not_asked_again(self):
		"""The order is in force: 100 received, 40 sent back. Reconciled, it read 60 received and asked the buyer for 40."""
		receipt = self.pay_without_an_invoice()
		with acting_as("client_admin"):
			refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(self.order.name, 1))
		order = frappe.get_doc("Sales Order", self.order.name)
		self.assertFalse(offline.count_still_owed(order))

		self.reconcile(receipt, refund)

		self.assertFalse(offline.count_still_owed(order))

	def test_an_order_written_again_then_cancelled_in_its_turn_asks_for_the_money(self):
		"""The new one was invoiced without taking the payment, then undone by a credit note: ERPNext keeps it submitted."""
		self.pay_without_an_invoice()
		self.cancel()
		again = self.write_again(self.order)
		again.db_set({"docstatus": 1, "custom_ecommerce_status": "Confirmed"})
		self.assertEqual(self.read_page(), 0)

		again.db_set("custom_ecommerce_status", "Cancelled")

		self.assertEqual(self.read_page(), self.paid)
		self.assertEqual([row["amount"] for row in self.read_home()], [self.paid])

	def pay_out_in_the_erp(self, receipt, amount=None, reference="ZZ-BANK-OUT"):
		payout = frappe.new_doc("Payment Entry")
		payout.update({"payment_type": "Pay", "company": receipt.company, "posting_date": nowdate()})
		payout.update({"party_type": "Customer", "party": receipt.party, "reference_date": nowdate()})
		payout.update({"paid_from": receipt.paid_to, "paid_to": receipt.paid_from, "reference_no": reference})
		amount = amount or receipt.paid_amount
		payout.update({"paid_amount": amount, "received_amount": amount})
		with acting_as("accountant"):
			payout.insert()
			payout.submit()
		return payout

	def test_a_refund_reconciled_on_an_invoiced_order_is_taken_off_once(self):
		"""100 received, 40 given back, then the invoice, then its credit note: 60 are due, whichever the accountant set the 40 against."""
		for against_the_note in (True, False):
			with self.subTest(against_the_note=against_the_note):
				self.order = self.make_order()
				receipt = self.pay_without_an_invoice()
				with acting_as("client_admin"):
					refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(self.order.name, 40))
				if not against_the_note:
					self.reconcile(receipt, refund)
				with acting_as("accountant"):
					invoice = make_sales_invoice(self.order.name)
					invoice.allocate_advances_automatically = 1
					invoice.insert()
					invoice.submit()
				self.cancel()
				self.assertEqual(self.read_page(), self.paid - 40)
				if against_the_note:
					note = frappe.get_doc("Sales Invoice", {"return_against": invoice.name})
					self.reconcile(note, refund, receipt.paid_from)

				self.assertEqual(self.read_page(), self.paid - 40)
				self.assertEqual([row["amount"] for row in self.read_home()], [self.paid - 40])
				self.give_back_the_rest()

	def reconcile(self, receipt, payout, account=None):
		reconcile(receipt, payout, self.order.customer, account or receipt.paid_from)

	def test_who_may_not_give_it_back_is_not_asked(self):
		self.pay_without_an_invoice()
		self.cancel()

		with patch("commera.orders.payments.can_record_payment", return_value=False):
			with patch("commera.api.admin.refunds.can_record_payment", return_value=False):
				self.assertEqual((self.read_page(), self.read_home()), (0, []))

	def test_the_home_says_that_there_are_more(self):
		with acting_as("client_admin"):
			record_payment(self.order.name, self.paid, "Bank transfer")
		self.cancel()
		other = self.make_order()
		with acting_as("client_admin"):
			record_payment(other.name, self.paid, "Bank transfer")
		self.cancel(other)

		with acting_as("client_admin"), patch.object(money_to_give_back, "SHOWN", 1):
			told = get_overview()["to_give_back"]

		self.assertEqual([row["name"] for row in told["orders"]], [other.name], "the last cancelled first")
		self.assertTrue(told["more"])

	def test_what_a_provider_gave_back_by_itself_is_not_asked_for(self):
		self.pay_without_an_invoice()
		self.cancel()

		sent = {"sent_by": "ZZ Provider"}
		with patch.object(money_to_give_back, "read_for_the_order", return_value=dict(sent)):
			self.assertEqual(self.read_page(), 0)
		with patch.object(money_to_give_back, "get_sent_refund", return_value=frappe._dict(sent)):
			self.assertEqual(self.read_home(), [])
