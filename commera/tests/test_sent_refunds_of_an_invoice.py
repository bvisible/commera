# //// Neoffice — added file (no upstream equivalent)
"""An invoice paid from the account, whose money the provider gave back on its own side: the request stays on the invoice
(an order of the office, an invoice for several orders), and Refund on the order says it and writes it as for a shop order."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.utils.data import flt, nowdate

from commera.api.admin.refunds import get_sales_order_refund_status
from commera.commera_payment_gateways.connectors import get_gateway_class
from commera.orders.refunds import cancel_shopper_order
from commera.orders.sent_refunds import get_sent_refund
from commera.platform.compat import make_sales_return
from commera.platform.roles import COMMERA_ADMIN
from commera.tests import test_invoice_payments as invoices
from commera.tests import test_swiss_payments as swiss
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_account_papers import bill, pay
from commera.tests.test_admin_orders import acting_as, make_test_sales_order
from commera.tests.test_invoice_payments import INVOICE, METHOD, REQUEST, TOTAL
from commera.tests.test_money_to_give_back import reconcile
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_sent_refunds_on_the_order import CASH_ACCOUNT, gave_back_at

PART = 30


class GivenBackCase(invoices.InvoiceCase):
	def setUp(self):
		super().setUp()
		self.merchant = make_staff_user(COMMERA_ADMIN)

	def pay_online(self, invoice, amount=TOTAL) -> str:
		"""The customer pays it from the account. Its first order."""
		self.invoice = invoice
		self.request = self.settle(self.start(invoice, amount)["reference_id"])
		self.assertEqual((self.request.ref_doctype, self.request.ref_docname), (INVOICE, invoice.name))
		return invoice.items[0].sales_order

	def make_two_orders(self) -> tuple:
		"""Of one customer, written by the office."""
		first = make_test_sales_order(order_type="Sales")
		second = frappe.copy_doc(first)
		second.insert(ignore_permissions=True)
		second.submit()
		for order in (first, second):
			order.db_set("owner", self.shopper)
		return first, second

	def give_back_at_the_provider(self, amount: float, reference: str | None = None):
		"""At its own desk: its webhook names a refund the shop did not ask for."""
		frappe.set_user("Administrator")
		self.request.reload()
		refund = self.request.record_external_refund(f"re_{frappe.generate_hash(length=12)}", amount)
		refund.db_set("reference", reference)
		refund.apply_gateway_status("succeeded")

	def read_page(self, order: str) -> dict:
		frappe.set_user(self.merchant)
		return get_sales_order_refund_status(order)

	def press_refund(self, order: str, page: dict) -> str:
		"""What both windows do with the amount they show."""
		frappe.set_user(self.merchant)
		return create_refund_payment_entry(order, page["refundable_amount"], expected_version=page["version"])

	def cancel(self, order: str):
		"""An order of the office is cancelled by who wrote it, who may give money back."""
		frappe.db.set_value("Sales Order", order, "owner", self.merchant)
		frappe.set_user(self.merchant)
		cancel_shopper_order(order)

	def credit(self, amount: float | None = None, order: str | None = None) -> str:
		"""The accountant's credit note on the invoice: all of it, one order's lines, or an amount."""
		frappe.set_user("Administrator")
		with acting_as("accountant"):
			note = make_sales_return(self.invoice.name)
			if order:
				note.set("items", [row for row in note.items if row.sales_order == order])
			if amount:
				note.items[0].update({"qty": -1, "rate": amount, "price_list_rate": amount})
				note.set("items", note.items[:1])
			note.update_outstanding_for_self = 1
			note.insert()
			note.submit()
		return note.name

	def pay_by_hand(self, note: str) -> str:
		"""The accountant pays a credit note with the bank's own reference."""
		with acting_as("accountant"):
			entry = get_payment_entry(INVOICE, note, bank_account=CASH_ACCOUNT)
			entry.update({"reference_no": "ZZ-SLIP", "reference_date": nowdate()})
			entry.insert()
			entry.submit()
		return entry.name

	def asked(self) -> list[float]:
		"""What the shop asked the provider to send."""
		return [refund["amount"] / 100 for refund in StubStripeClient.created_refunds]

	def assert_offers(self, order: str, amount: float, sent_by=METHOD) -> dict:
		page = self.read_page(order)
		self.assertTrue(page["can_refund"])
		self.assertFalse(page["manual"])  # nobody is asked to give it back by hand
		self.assertEqual((flt(page["refundable_amount"], 2), page.get("sent_by")), (amount, sent_by))
		return page

	def assert_waits(self, *orders, says: str = "write a payment to the customer"):
		"""No button, why, and a refusal in the same words."""
		for order in orders:
			page = self.read_page(order)
			self.assertFalse(page["can_refund"])
			self.assertIn(says, page["doubt"])
			self.assertIn(self.request.order_ref, page["doubt"])
			with self.assertRaisesRegex(frappe.ValidationError, says):
				create_refund_payment_entry(order)

	def assert_booked(self, *amounts):
		"""Each refund of the provider is one payment in the books."""
		frappe.set_user("Administrator")
		filters = {"payment_request": self.request.name, "status": "Processed"}
		sent = frappe.get_all("Gateway Refund", filters, ["amount", "payment_entry"])
		self.assertEqual(sorted(flt(row.amount) for row in sent), sorted(amounts))
		filters = {"payment_type": "Pay", "docstatus": 1, "party": self.invoice.customer}
		paid = frappe.get_all("Payment Entry", filters, ["name", "paid_amount"])
		self.assertEqual(
			{row.payment_entry: flt(row.amount) for row in sent},
			{row.name: flt(row.paid_amount) for row in paid},
		)


class TestAnInvoiceOfOneOrder(GivenBackCase):
	def setUp(self):
		super().setUp()
		self.order = self.pay_online(self.make_invoice())

	def test_all_of_it_is_said_then_written_and_nothing_is_sent(self):
		self.give_back_at_the_provider(TOTAL)

		self.press_refund(self.order, self.assert_offers(self.order, TOTAL))

		self.assertEqual(self.asked(), [])
		self.assert_booked(TOTAL)
		page = self.read_page(self.order)
		self.assertFalse(page["can_refund"])
		self.assertEqual(flt(page["amount_refunded"]), TOTAL)
		self.assertNotIn("sent_by", page)

	def test_a_part_waits_for_its_credit_note_then_is_written(self):
		self.give_back_at_the_provider(PART)
		page = self.assert_offers(self.order, PART)
		with self.assertRaisesRegex(frappe.ValidationError, "credit note"):  # as for a shop order
			self.press_refund(self.order, page)
		self.credit(PART)

		self.press_refund(self.order, self.assert_offers(self.order, PART))

		self.assertEqual(self.asked(), [])
		self.assert_booked(PART)
		page = self.read_page(self.order)
		self.assertEqual((flt(page["refundable_amount"]), page["manual"]), (TOTAL - PART, False))
		self.assertNotIn("sent_by", page)

	def test_the_rest_alone_goes_back_after_a_part(self):
		half = TOTAL / 2  # one of its two units
		self.give_back_at_the_provider(half)
		self.credit(half)
		self.press_refund(self.order, self.assert_offers(self.order, half))

		self.press_refund(self.order, self.assert_offers(self.order, half, sent_by=None))

		self.assertEqual(self.asked(), [half])
		self.assert_booked(half, half)
		self.assertFalse(self.read_page(self.order)["can_refund"])

	def test_two_parts_that_make_all_of_it_need_no_credit_note_first(self):
		self.give_back_at_the_provider(PART)
		self.give_back_at_the_provider(TOTAL - PART)
		for amount in (PART, TOTAL - PART):
			self.press_refund(self.order, self.assert_offers(self.order, amount))
		self.assertEqual(self.asked(), [])
		self.assert_booked(PART, TOTAL - PART)
		self.assertFalse(self.read_page(self.order)["can_refund"])

	def test_a_cancel_writes_it_and_leaves_nothing_to_give_back(self):
		self.give_back_at_the_provider(TOTAL)
		self.cancel(self.order)
		self.assertEqual(self.asked(), [])
		self.assert_booked(TOTAL)
		page = self.read_page(self.order)
		self.assertEqual((page["can_refund"], flt(page["to_give_back"])), (False, 0))

	def test_a_cancel_asks_for_the_rest_alone(self):
		self.give_back_at_the_provider(PART)
		self.cancel(self.order)
		self.assertEqual(self.asked(), [TOTAL - PART])
		self.assert_booked(PART, TOTAL - PART)

	def test_a_silence_is_looked_up_then_written(self):
		gateway = get_gateway_class(METHOD)
		page = self.read_page(self.order)
		with patch.object(gateway, "refund_payment", side_effect=TimeoutError("no answer")):
			with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):
				self.press_refund(self.order, page)
		page = self.read_page(self.order)
		self.assertTrue(page["can_refund"])  # the button asks the provider again, for a shop order too
		self.assertIn("no clear answer", page["doubt"])

		shown = [{"refund_id": "re_late", "status": "succeeded", "amount": TOTAL}]
		with patch.object(gateway, "list_refunds", return_value=shown):
			with self.assertRaisesRegex(frappe.ValidationError, "This refund has changed"):
				self.press_refund(self.order, page)
		self.press_refund(self.order, self.assert_offers(self.order, TOTAL))

		self.assertEqual(self.asked(), [])
		self.assert_booked(TOTAL)

	def test_what_the_accountant_wrote_by_hand_is_told_first(self):
		self.give_back_at_the_provider(PART)
		entry = self.pay_by_hand(self.credit(PART))
		page = self.assert_offers(self.order, PART)
		self.assertIn(entry, page["warning"])
		with self.assertRaisesRegex(frappe.ValidationError, "already shows a payment"):
			create_refund_payment_entry(self.order)

	def test_a_provider_that_does_not_say_how_much_asks_for_the_amount(self):
		with gave_back_at("2999-01-01"):
			page = self.assert_offers(self.order, TOTAL)
			self.assertTrue(page["ask_amount"])
			with self.assertRaisesRegex(frappe.ValidationError, "check the amount there"):
				create_refund_payment_entry(self.order)

	def test_who_may_not_pay_reads_nothing_of_it(self):
		self.give_back_at_the_provider(TOTAL)
		frappe.set_user(make_staff_user("Sales User"))
		page = get_sales_order_refund_status(self.order)
		self.assertFalse(page.keys() & {"sent_by", "doubt"})


class TestAnOrderBilledTwice(GivenBackCase):
	"""One invoice for each of its two units."""

	def setUp(self):
		super().setUp()
		invoice = self.make_invoice()
		self.order = invoice.items[0].sales_order
		self.bills = []
		with acting_as("head_accountant"):
			invoice.cancel()
			for _unit in range(2):
				bill = make_sales_invoice(self.order)
				bill.items[0].qty = 1
				bill.insert()
				bill.submit()
				self.bills.append(bill)

	def test_a_cancel_asks_for_the_rest_of_that_payment_alone(self):
		half = TOTAL / 2
		self.pay_online(self.bills[0], half)
		pay(self.bills[1], half)
		self.give_back_at_the_provider(PART)

		self.cancel(self.order)

		self.assertEqual(self.asked(), [half - PART])
		self.assert_booked(PART, half - PART)

	def test_a_cancel_takes_nothing_off_the_other_payment(self):
		"""Both online: the first goes back whole, what went back of the second is written, its rest stays offered."""
		half = TOTAL / 2
		for invoice in self.bills:
			self.pay_online(invoice, half)
		self.give_back_at_the_provider(PART)

		self.cancel(self.order)

		self.assertEqual(self.asked(), [half])
		self.assertEqual(flt(self.read_page(self.order)["refundable_amount"]), half - PART)


class TestAnInvoiceOfTwoOrders(GivenBackCase):
	"""Nothing says for which of them the provider gave money back: the accountant writes it on the invoice."""

	def setUp(self):
		super().setUp()
		first, second = self.make_two_orders()
		both = make_sales_invoice(first.name, ignore_permissions=True)
		both = make_sales_invoice(second.name, target_doc=both, ignore_permissions=True)
		both.insert(ignore_permissions=True)
		both.submit()
		self.pay_online(both, 2 * TOTAL)
		self.orders = (first.name, second.name)

	def write_it_at_the_desk(self, note: str):
		"""As the page says: the mode of payment and the reference of the payment."""
		with acting_as("accountant"):
			entry = get_payment_entry(INVOICE, note, bank_account=self.entries(self.request)[0].paid_to)
			entry.update({"mode_of_payment": METHOD, "reference_no": self.request.order_ref})
			entry.reference_date = nowdate()
			entry.insert()
			entry.submit()

	def test_all_of_it_is_written_at_the_desk_and_nothing_is_sent(self):
		self.give_back_at_the_provider(2 * TOTAL)
		self.assert_waits(*self.orders)
		self.write_it_at_the_desk(self.credit())
		self.assertEqual(self.asked(), [])
		self.assert_booked(2 * TOTAL)
		for order in self.orders:
			page = self.read_page(order)
			self.assertFalse(page["can_refund"])
			self.assertNotIn("doubt", page)

	def test_a_part_waits_too_and_nobody_cancels_over_it(self):
		self.give_back_at_the_provider(PART)
		self.assert_waits(*self.orders)
		with self.assertRaisesRegex(frappe.ValidationError, "write a payment to the customer"):
			self.cancel(self.orders[0])
		self.write_it_at_the_desk(self.credit(PART))
		self.assertEqual(self.asked(), [])
		self.assert_booked(PART)

	def test_a_provider_that_does_not_say_how_much_waits_too(self):
		with gave_back_at("2999-01-01"):
			self.assert_waits(*self.orders)

	def test_what_the_accountant_wrote_by_hand_is_told(self):
		self.give_back_at_the_provider(PART)
		entry = self.pay_by_hand(self.credit(PART))
		self.assert_waits(*self.orders, says="may already show it")
		self.assertIn(entry, self.read_page(self.orders[0])["doubt"])

	def test_the_other_one_is_cancelled_for_its_own_money(self):
		first, second = self.orders
		self.give_back_at_the_provider(TOTAL, reference=second)
		self.cancel(first)
		self.assertEqual(self.asked(), [TOTAL])
		self.credit(order=second)
		self.press_refund(second, self.assert_offers(second, TOTAL))
		self.assertEqual(self.asked(), [TOTAL])
		self.assert_booked(TOTAL, TOTAL)

	def test_what_the_desk_wrote_for_one_takes_nothing_off_the_other(self):
		first, second = self.orders
		self.give_back_at_the_provider(TOTAL)
		self.write_it_at_the_desk(self.credit(order=second))
		self.assertEqual(flt(self.read_page(first)["refundable_amount"]), TOTAL)
		self.cancel(first)
		self.assertEqual(self.asked(), [TOTAL])

	def test_a_payment_entered_again_for_the_other_order_is_of_that_one(self):
		"""The accountant paid the wrong credit note, cancels it and amends it. An amendment copies every field."""
		first, second = self.orders
		self.give_back_at_the_provider(TOTAL)
		wrong, right = self.credit(order=second), self.credit(order=first)
		self.write_it_at_the_desk(wrong)
		with acting_as("head_accountant"):
			filters = {"payment_type": "Pay", "docstatus": 1, "party": self.invoice.customer}
			(name,) = frappe.get_all("Payment Entry", filters, pluck="name")
			before = frappe.get_doc("Payment Entry", name)
			before.cancel()
			entry = frappe.copy_doc(before)
			entry.update({"amended_from": name, "docstatus": 0, "remarks": before.remarks})
			entry.references[0].reference_name = right
			entry.insert()
			entry.submit()
		self.assertFalse(self.read_page(first)["can_refund"])
		self.assertEqual(flt(self.read_page(second)["refundable_amount"]), TOTAL)
		self.press_refund(second, self.assert_offers(second, TOTAL, sent_by=None))
		self.assertEqual(self.asked(), [TOTAL])

	def test_what_was_asked_for_one_of_them_is_written_on_it(self):
		first, second = self.orders
		self.credit(order=second)
		self.give_back_at_the_provider(TOTAL, reference=second)
		page = self.read_page(first)
		self.assertFalse(page["can_refund"])
		self.assertIn(second, page["doubt"])
		self.press_refund(second, self.assert_offers(second, TOTAL))
		self.assertEqual(self.asked(), [])
		self.assert_booked(TOTAL)
		self.assertIsNone(get_sent_refund(first))
		self.assertEqual(frappe.db.get_value(REQUEST, self.request.name, "status"), "Partially Refunded")


class TestAnInvoiceInAnotherCurrency(GivenBackCase):
	def test_a_cancel_asks_for_what_the_provider_still_holds_to_the_cent(self):
		"""The books hold 80 cents for one: their rounding would ask one cent more than what is left, and be refused."""
		invoice = self.make_invoice(currency=invoices.hooks.FOREIGN_CURRENCY, conversion_rate=0.8)
		order = self.pay_online(invoice)
		self.give_back_at_the_provider(1.03)
		self.cancel(order)
		self.assertEqual(self.asked(), [298.97])


class TestAPaymentMovedAfterwards(GivenBackCase):
	"""The request names the invoice it was made for. The money is of the order its payment pays today."""

	def setUp(self):
		super().setUp()
		self.first, self.second = self.make_two_orders()
		self.invoice = bill(self.first)

	def pay_twice(self, by_transfer=TOTAL):
		"""The office enters a transfer while the customer is on the provider's page."""
		reference = self.start(self.invoice, TOTAL)["reference_id"]
		pay(self.invoice, by_transfer)
		self.request = self.settle(reference)
		(self.entry,) = self.entries(self.request)

	def use_on(self, invoice):
		"""The accountant sets the advance against another invoice, as the shop is told to."""
		with acting_as("accountant"):
			desk = frappe.get_doc("Payment Reconciliation")
			desk.update({"company": invoice.company, "party_type": "Customer", "party": invoice.customer})
			desk.receivable_payable_account = invoice.debit_to
			desk.get_unreconciled_entries()
			money = [row.as_dict() for row in desk.payments if row.reference_name == self.entry.name]
			owed = [row.as_dict() for row in desk.invoices if row.invoice_number == invoice.name]
			desk.allocate_entries(frappe._dict(payments=money, invoices=owed))
			desk.reconcile()

	def test_it_is_written_on_the_order_it_pays_and_the_first_keeps_its_transfer(self):
		self.pay_twice()
		self.use_on(bill(self.second))
		self.give_back_at_the_provider(TOTAL)

		page = self.read_page(self.first.name)
		self.assertFalse(page.keys() & {"sent_by", "doubt"})
		self.cancel(self.first.name)
		page = self.read_page(self.first.name)
		self.assertEqual((flt(page["refundable_amount"]), page["manual"]), (TOTAL, True))
		self.assert_booked_so_far()

		self.press_refund(self.second.name, self.assert_offers(self.second.name, TOTAL))
		self.assertEqual(self.asked(), [])
		self.assert_booked(TOTAL)

	def issue_again(self, rate: float | None = None):
		"""The accountant cancels the invoice and issues it again, at another price or not."""
		with acting_as("head_accountant"):
			frappe.get_doc(INVOICE, self.invoice.name).cancel()
			invoice = frappe.copy_doc(frappe.get_doc(INVOICE, self.invoice.name))
			invoice.update({"amended_from": self.invoice.name, "docstatus": 0})
			if rate:
				invoice.items[0].update({"rate": rate, "price_list_rate": rate})
			invoice.insert()
			invoice.submit()
		return invoice

	def assert_nothing_moves(self):
		"""The right invoice keeps its sale, and a cancel asks nothing of the provider."""
		self.assert_waits(self.first.name)
		with self.assertRaisesRegex(frappe.ValidationError, "write a payment to the customer"):
			self.cancel(self.first.name)
		self.assertEqual(self.asked(), [])
		notes = {"customer": self.first.customer, "is_return": 1}
		self.assertFalse(frappe.db.exists(INVOICE, notes))

	def test_an_invoice_issued_again_for_less_waits_for_the_accountant(self):
		self.pay_online(self.invoice)
		self.issue_again(rate=TOTAL / 3)  # each of the two units
		self.give_back_at_the_provider(TOTAL / 3)
		self.assert_nothing_moves()

	def test_an_invoice_issued_again_and_paid_by_transfer_keeps_its_sale(self):
		self.pay_online(self.invoice)
		pay(self.issue_again())
		self.give_back_at_the_provider(TOTAL)
		self.assert_nothing_moves()

	def test_an_invoice_paid_twice_is_said_too(self):
		"""The second payment is for no order: no page of the shop read it."""
		self.pay_twice()
		self.give_back_at_the_provider(TOTAL)
		page = self.read_page(self.first.name)
		self.assertFalse(page["can_refund"])
		self.assertIn("write a payment to the customer", page["doubt"])
		self.assertIn(self.request.order_ref, page["doubt"])

	def test_one_paid_twice_and_already_written_by_hand_holds_nothing(self):
		"""With the bank's own reference, tied to nothing: it makes up for the second payment."""
		self.pay_twice()
		self.give_back_at_the_provider(TOTAL)
		with acting_as("accountant"):
			self.write_to_the_customer(TOTAL, "ZZ-SLIP")
		page = self.read_page(self.first.name)
		self.assertFalse(page.keys() & {"sent_by", "doubt"})
		self.assertEqual((flt(page["refundable_amount"]), page["manual"]), (TOTAL, True))

	def test_the_customers_other_order_says_nothing_of_it(self):
		self.pay_twice()
		self.give_back_at_the_provider(TOTAL)
		self.assertNotIn("doubt", self.read_page(self.second.name))

	def test_what_the_invoice_did_not_owe_is_not_written_twice(self):
		"""The accountant wrote it with the bank's own reference: the page names that payment."""
		half = TOTAL / 2
		self.pay_twice(half)
		self.give_back_at_the_provider(half)
		with acting_as("accountant"):
			entry = self.write_to_the_customer(half, "ZZ-SLIP")
		self.assert_names(entry)
		with acting_as("accountant"):
			reconcile(
				self.entry, frappe.get_doc("Payment Entry", entry), self.entry.party, self.entry.paid_from
			)
		self.assert_names(entry)

	def assert_names(self, entry: str):
		page = self.read_page(self.first.name)
		self.assertFalse(page["can_refund"])
		self.assertIn(f"{entry} may already show it", page["doubt"])

	def test_a_payment_recorded_again_under_another_mode_waits(self):
		"""Nobody is asked to give back by hand what the provider gave back."""
		self.pay_online(self.invoice)
		(online,) = self.entries(self.request)
		with acting_as("head_accountant"):
			frappe.get_doc("Payment Entry", online.name).cancel()
			entry = get_payment_entry(INVOICE, self.invoice.name, bank_account=CASH_ACCOUNT)
			entry.update({"reference_no": self.request.order_ref, "reference_date": nowdate()})
			entry.insert()
			entry.submit()
		self.give_back_at_the_provider(TOTAL)
		self.assert_waits(self.first.name)
		self.assert_names(self.pay_by_hand(self.credit()))  # and nobody writes it twice

	def test_two_payments_for_an_invoice_issued_again_for_less_wait(self):
		"""Each is under what it asks, both are over: one Refund would credit all the sale."""
		half = TOTAL / 2
		pay(self.invoice, half)
		self.pay_online(self.invoice, half)
		self.issue_again(rate=TOTAL * 0.375)  # 225 for 300
		self.give_back_at_the_provider(half)
		self.assert_nothing_moves()

	def test_a_payment_moved_in_part_is_still_of_both(self):
		"""What is left of it is the first order's: a cancel would ask the provider for it once more."""
		self.pay_online(self.invoice)
		(self.entry,) = self.entries(self.request)
		with acting_as("head_accountant"):
			frappe.get_doc(INVOICE, self.invoice.name).cancel()
		self.use_on(bill(self.second, qty=1))
		self.give_back_at_the_provider(TOTAL / 2)
		self.assert_waits(self.first.name, self.second.name)
		with self.assertRaisesRegex(frappe.ValidationError, "write a payment to the customer"):
			self.cancel(self.first.name)
		self.assertEqual(self.asked(), [])

	def test_a_refund_asked_for_the_first_is_written_on_the_one_its_money_pays(self):
		"""The provider answers once the accountant has moved the payment."""
		self.pay_online(self.invoice)
		(self.entry,) = self.entries(self.request)
		with acting_as("head_accountant"):
			frappe.get_doc(INVOICE, self.invoice.name).cancel()
		self.use_on(bill(self.second))
		self.give_back_at_the_provider(TOTAL, reference=self.first.name)
		self.assertNotIn("doubt", self.read_page(self.first.name))
		self.press_refund(self.second.name, self.assert_offers(self.second.name, TOTAL))
		self.assertEqual(self.asked(), [])
		self.assert_booked(TOTAL)

	def test_the_first_order_keeps_nothing_of_a_payment_moved_to_the_other(self):
		"""The entry still names the first one: the ERP does not rewrite it."""
		self.pay_online(self.invoice)
		with acting_as("head_accountant"):
			frappe.get_doc(INVOICE, self.invoice.name).cancel()
		(self.entry,) = self.entries(self.request)
		self.use_on(bill(self.second))
		again = bill(self.first)
		pay(again)
		self.give_back_at_the_provider(TOTAL)
		page = self.read_page(self.first.name)
		self.assertFalse(page.keys() & {"sent_by", "doubt"})
		self.assertEqual((flt(page["refundable_amount"]), page["manual"]), (TOTAL, True))
		self.assert_offers(self.second.name, TOTAL)

	def test_a_payment_entered_again_in_two_parts_waits(self):
		"""One for each order: nobody can say whose money went back."""
		self.pay_online(self.invoice)
		(whole,) = self.entries(self.request)
		with acting_as("head_accountant"):
			frappe.get_doc("Payment Entry", whole.name).cancel()
		half = TOTAL / 2
		for invoice in (self.invoice, bill(self.second)):
			with acting_as("accountant"):
				part = get_payment_entry(INVOICE, invoice.name, party_amount=half, bank_account=whole.paid_to)
				part.update({"mode_of_payment": METHOD, "reference_no": self.request.order_ref})
				part.reference_date = nowdate()
				part.insert()
				part.submit()
		self.give_back_at_the_provider(PART)
		self.assert_waits(self.first.name, self.second.name)

	def assert_booked_so_far(self, amount: float = 0):
		filters = {"payment_type": "Pay", "docstatus": 1, "party": self.first.customer}
		self.assertEqual(sum(frappe.get_all("Payment Entry", filters, pluck="paid_amount")), amount)

	def write_to_the_customer(self, amount: float, reference: str) -> str:
		"""A payment out that names no document."""
		entry = frappe.new_doc("Payment Entry")
		for field in ("company", "party_type", "party", "mode_of_payment"):
			entry.set(field, self.entry.get(field))
		entry.update(
			{"payment_type": "Pay", "paid_from": self.entry.paid_to, "paid_to": self.entry.paid_from}
		)
		entry.update({"paid_amount": amount, "received_amount": amount})
		entry.update({"reference_no": reference, "reference_date": nowdate()})
		entry.setup_party_account_field()
		entry.set_missing_values()
		entry.insert()
		entry.submit()
		return entry.name

	def test_what_the_invoice_did_not_owe_is_written_to_the_customer(self):
		"""No credit note is asked for money that paid nothing."""
		half = TOTAL / 2
		self.pay_twice(half)
		self.give_back_at_the_provider(half)
		self.assert_waits(self.first.name)
		with acting_as("accountant"):
			self.write_to_the_customer(half, self.entry.reference_no)
		self.assert_booked(half)
		self.assertNotIn("doubt", self.read_page(self.first.name))

	def test_a_payment_the_accountant_cancelled_is_no_money_of_the_order(self):
		"""Given back, then taken out of the books: nothing came in, nothing went out. The customer paid by transfer since."""
		self.pay_online(self.invoice)
		self.give_back_at_the_provider(TOTAL)
		with acting_as("head_accountant"):
			self.entries(self.request)[0].cancel()
		self.invoice.reload()
		pay(self.invoice)
		page = self.read_page(self.first.name)
		self.assertFalse(page.keys() & {"sent_by", "doubt"})
		self.assertEqual((flt(page["refundable_amount"]), page["manual"]), (TOTAL, True))

	def test_a_cancel_counts_it_once_beside_a_shared_transfer(self):
		"""Half by a transfer that also paid the other order, half online on an invoice cancelled since."""
		with acting_as("head_accountant"):
			self.invoice.cancel()
		half = TOTAL / 2
		self.pay_both_by_transfer(half)
		self.pay_and_lose_the_invoice(half)
		self.give_back_at_the_provider(PART)

		self.cancel(self.first.name)

		self.assertEqual(self.asked(), [])
		# The rest came in online: the provider gives it back, once Refund asks.
		self.assert_booked_so_far(half + PART)
		self.press_refund(self.first.name, self.assert_offers(self.first.name, half - PART, sent_by=None))
		self.assertEqual(self.asked(), [half - PART])
		self.assert_booked_so_far(TOTAL)

	def test_a_cancel_loses_nothing_of_a_shared_transfer(self):
		"""The payment online came first and is all gone: the cancel writes it, and the transfer's half that it detaches."""
		with acting_as("head_accountant"):
			self.invoice.cancel()
		half = TOTAL / 2
		self.pay_and_lose_the_invoice(half)
		self.pay_both_by_transfer(half)
		self.give_back_at_the_provider(half)

		self.cancel(self.first.name)

		self.assertEqual(self.asked(), [])
		self.assert_booked_so_far(TOTAL)

	def test_a_cancel_writes_its_own_part_of_a_payment_of_both(self):
		"""One payment online for two orders nobody billed: what the cancel detaches is what went back."""
		with acting_as("head_accountant"):
			self.invoice.cancel()
		half = TOTAL / 2
		self.pay_and_lose_the_invoice(half)
		(online,) = self.entries(self.request)
		with acting_as("head_accountant"):
			frappe.get_doc("Payment Entry", online.name).cancel()
		self.request.db_set({"ref_doctype": "Sales Order", "ref_docname": self.first.name})
		self.pay_both_by_transfer(half, mode_of_payment=METHOD, reference_no=self.request.order_ref)
		self.give_back_at_the_provider(half)

		self.cancel(self.first.name)

		self.assertEqual(self.asked(), [])
		self.assert_booked(half)

	def pay_and_lose_the_invoice(self, amount: float):
		invoice = bill(self.first, qty=1)
		self.pay_online(invoice, amount)
		with acting_as("head_accountant"):
			frappe.get_doc(INVOICE, invoice.name).cancel()

	def pay_both_by_transfer(self, half: float, **online):
		transfer = get_payment_entry(
			"Sales Order", self.first.name, party_amount=half, bank_account=CASH_ACCOUNT
		)
		shared = {"total_amount": TOTAL, "outstanding_amount": TOTAL, "allocated_amount": TOTAL}
		shared.update({"reference_doctype": "Sales Order", "reference_name": self.second.name})
		transfer.append("references", shared)
		transfer.update({"paid_amount": half + TOTAL, "received_amount": half + TOTAL})
		transfer.update({"reference_no": "ZZ-TRANSFER", "reference_date": nowdate()} | online)
		transfer.insert(ignore_permissions=True)
		transfer.submit()


class TestAPaymentGivenBackOnce(swiss.SwissGatewayCase):
	"""Payrexx, Wallee and TWINT say that money went back, not how much."""

	start = invoices.TestSwissInvoicePayments.start
	give_back_at_the_provider = swiss.TestSwissGatewayPayments.give_back_at_the_provider

	def setUp(self):
		super().setUp()
		self.merchant = make_staff_user(COMMERA_ADMIN)
		self.shopper = invoices.make_website_user()
		order = make_test_sales_order(order_type="Sales")
		order.db_set("owner", self.shopper)
		self.order, self.invoice = order.name, bill(order)

	def test_all_of_it_is_written_and_nothing_is_asked(self):
		_session, request = self.start("payrexx", "Payrexx")
		frappe.set_user("Administrator")
		self.intent = self.settle(request)
		self.give_back_at_the_provider()

		frappe.set_user(self.merchant)
		page = get_sales_order_refund_status(self.order)
		self.assertEqual((page["sent_by"], page["ask_amount"], page["manual"]), ("Payrexx", True, False))
		create_refund_payment_entry(self.order, TOTAL, expected_version=page["version"])

		self.assertEqual(self.driver.refunds, [])
		self.assertIsNone(get_sent_refund(self.order))
		self.assertFalse(get_sales_order_refund_status(self.order)["can_refund"])
