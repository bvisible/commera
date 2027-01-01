# //// Neoffice — added file (no upstream equivalent)
"""The order's own page, when a provider gave money back and the books do not show it: Refund and Cancel write it down,
never send it again and never close the order without it."""

from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt, nowdate

from commera import refunds
from commera.api.admin.refunds import get_sales_order_refund_status
from commera.commera_payment_gateways.connectors import get_gateway_class
from commera.orders import sent_refunds
from commera.orders.invoicing import create_payment_entry
from commera.orders.refunds import cancel_shopper_order
from commera.platform.roles import COMMERA_ADMIN
from commera.tests import test_order_refunds as orders
from commera.tests.hidden_gateways import register_hidden_gateways
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_orders import acting_as, make_test_sales_order
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_order_refunds import CASH_ACCOUNT, invoice_of


class OrderPageCase(IntegrationTestCase):
	ensure_mode_of_payment = orders.TestOrderRefunds.ensure_mode_of_payment
	make_gateway_order = orders.TestOrderRefunds.make_gateway_order
	gateway_refunds = orders.TestOrderRefunds.gateway_refunds
	credit_notes_of = orders.TestOrderRefunds.credit_notes_of
	refunds_for = orders.TestOrderRefunds.refunds_for
	return_one_unit = orders.TestOrderRefunds.return_one_unit
	act_as = orders.TestOrderRefunds.act_as
	act_as_shopper_of = orders.TestOrderRefunds.act_as_shopper_of

	def setUp(self):
		register_hidden_gateways(self.addCleanup)  # the test provider answers through one of them
		self.enterContext(testing.without_commits())  # the provider's calls commit: nothing of a test stays
		self.addCleanup(testing.reset)
		self.addCleanup(frappe.set_user, "Administrator")
		self.order, self.request = self.make_gateway_order(make_test_sales_order())
		# After the order: the first one of the class makes the gateway, which nobody knows before.
		self.gateway = get_gateway_class(testing.TEST_GATEWAY)
		self.total = flt(self.order.grand_total)
		self.half = self.total / 2  # one of its two units
		self.late = f"rfnd_{frappe.generate_hash(length=12)}"

	def credit_half(self) -> str:
		"""The merchant's credit note for one unit, whoever goes on."""
		user = frappe.session.user
		frappe.set_user("Administrator")
		note = self.return_one_unit(self.order)
		frappe.set_user(user)
		return note

	def meet_a_silence(self, gesture, says: str = "no clear answer"):
		"""The provider sends the money and its answer is lost."""
		with patch.object(self.gateway, "refund_payment", side_effect=TimeoutError("no answer")):
			with self.assertRaisesRegex(frappe.ValidationError, says):
				gesture()
		return frappe.get_last_doc("Gateway Refund", {"payment_request": self.request.name})

	def the_provider_shows(self, amount: float):
		shown = [{"refund_id": self.late, "status": "processed", "amount": amount}]
		return patch.object(self.gateway, "list_refunds", return_value=shown)

	def nothing_more_is_sent(self):
		return patch.object(self.gateway, "refund_payment", side_effect=AssertionError("asked again"))

	def give_back_unbooked(self, amount: float):
		"""Given back at the provider's own desk: its webhook says so, the books do not."""
		user = frappe.session.user
		testing.send_external_refund_webhook(self.request.name, amount)
		frappe.set_user(user)

	def assert_all_given_back(self, *amounts):
		"""Every refund of the provider is one payment in the books, and nothing is left owed."""
		frappe.set_user("Administrator")
		asked = self.gateway_refunds(self.request)
		self.assertEqual(sorted(flt(row.amount) for row in asked), sorted(amounts))
		self.assertEqual({row.status for row in asked}, {"Processed"})
		paid = {row.name: flt(row.paid_amount) for row in self.refunds_for(self.order)}
		self.assertEqual({row.payment_entry: flt(row.amount) for row in asked}, paid)

	def assert_notes_are_paid(self):
		notes = self.credit_notes_of(invoice_of(self.order))
		self.assertEqual(sum(flt(note.grand_total) for note in notes), -self.total)
		self.assertEqual([flt(note.outstanding_amount) for note in notes], [0] * len(notes))


class TestCancel(OrderPageCase):
	def cancel(self):
		cancel_shopper_order(self.order.name)

	def test_a_silence_then_an_answer_is_booked_once(self):  # role-check: ok the shopper cancels
		self.act_as_shopper_of(self.order)
		self.meet_a_silence(self.cancel, says="Contact the store")
		with self.the_provider_shows(self.total), self.nothing_more_is_sent():
			self.cancel()
		self.assert_all_given_back(self.total)
		self.assert_notes_are_paid()
		self.assertEqual(self.order.reload().status, "Closed")

	def test_an_order_without_an_invoice(self):  # role-check: ok the shopper cancels
		self.unbill()
		self.act_as_shopper_of(self.order)
		self.meet_a_silence(self.cancel, says="Contact the store")
		with self.the_provider_shows(self.total), self.nothing_more_is_sent():
			self.cancel()
		self.assertEqual(self.order.reload().docstatus, 2)
		self.assert_all_given_back(self.total)

	def unbill(self):
		"""Paid at checkout and not billed yet: the money is an advance on the order."""
		invoice = frappe.get_doc("Sales Invoice", invoice_of(self.order))
		receipt = frappe.get_doc("Payment Entry", {"reference_no": self.request.order_ref, "docstatus": 1})
		with acting_as("head_accountant"):
			receipt.cancel()
			invoice.reload().cancel()
			advance = get_payment_entry("Sales Order", self.order.name)
			kept = ("mode_of_payment", "paid_to", "reference_no")
			advance.update({key: receipt.get(key) for key in kept} | {"reference_date": nowdate()})
			advance.insert()
			advance.submit()

	def test_what_already_went_back_is_not_asked_again_with_the_rest(self):
		self.give_back_unbooked(self.total * 0.3)
		self.give_back_unbooked(self.total * 0.2)
		self.act_as_shopper_of(self.order)
		self.cancel()
		self.assert_all_given_back(self.total * 0.3, self.total * 0.2, self.total * 0.5)
		self.assert_notes_are_paid()

	def test_a_silence_keeps_the_order_open(self):  # role-check: ok the shopper cancels
		self.act_as_shopper_of(self.order)
		self.meet_a_silence(self.cancel, says="Contact the store")
		with self.assertRaisesRegex(frappe.ValidationError, "refund is pending"):
			self.cancel()
		self.assertNotEqual(self.order.reload().status, "Closed")
		self.assertEqual((self.refunds_for(self.order), len(self.gateway_refunds(self.request))), ([], 1))

	def test_who_may_not_pay_does_not_write_it_down_by_cancelling(self):
		self.unbill()  # an invoice alone asks for that right already
		self.give_back_unbooked(self.total)
		self.act_as_a_seller()
		with self.assertRaises(frappe.PermissionError):
			self.cancel()
		self.assertEqual(self.refunds_for(self.order), [])

	def act_as_a_seller(self):
		self.order.db_set("order_type", "Sales")
		seller = make_staff_user("Sales User")
		self.order.db_set("owner", seller)
		frappe.set_user(seller)

	def test_who_may_not_pay_reads_no_amount_in_the_refusal(self):
		self.unbill()
		self.give_back_unbooked(self.total)
		says = patch.object(sent_refunds, "find_doubt", return_value="60 left by PAY-1")
		self.act_as_a_seller()
		with says, self.assertRaises(frappe.PermissionError):
			self.cancel()

	def test_a_receipt_written_under_another_mode_does_not_hide_the_refund(self):
		receipt = {"reference_no": self.request.order_ref, "payment_type": "Receive", "docstatus": 1}
		frappe.db.set_value("Payment Entry", receipt, "mode_of_payment", "Cash")
		self.give_back_unbooked(self.half)
		note = self.credit_half()
		self.act_as_shopper_of(self.order)
		with self.assertRaisesRegex(frappe.ValidationError, "Contact the store"):
			self.cancel()

		self.act_as(COMMERA_ADMIN)
		with self.assertRaisesRegex(frappe.ValidationError, self.request.order_ref):
			create_refund_payment_entry(self.order.name)
		with acting_as("accountant"), self.nothing_more_is_sent():  # as that message says
			entry = get_payment_entry("Sales Invoice", note, bank_account=CASH_ACCOUNT)
			entry.update({"reference_no": self.request.order_ref, "reference_date": nowdate()})
			entry.mode_of_payment = testing.TEST_GATEWAY
			entry.insert()
			entry.submit()
		self.assertEqual([row.payment_entry for row in self.gateway_refunds(self.request)], [entry.name])
		self.assertIsNone(sent_refunds.get_sent_refund(self.order.name))

	def test_one_not_known_yet_does_not_hide_the_next(self):
		self.credit_half()
		self.give_back_unbooked(self.half)
		self.act_as(COMMERA_ADMIN)
		waiting = {"doctype": "Gateway Refund", "payment_request": self.request.name, "status": "Pending"}
		waiting = frappe.get_doc(
			{**waiting, "amount": 1, "refund_id": self.late, "reference": self.order.name}
		)
		waiting.insert(ignore_permissions=True)
		waiting.db_set("creation", "2000-01-01", update_modified=False)
		with self.nothing_more_is_sent():
			sent_refunds.write_down_all(self.order.name)
		self.assertEqual([flt(row.paid_amount) for row in self.refunds_for(self.order)], [self.half])

	def test_what_another_order_of_the_payment_asked_for_is_not_this_ones(self):
		self.credit_half()
		other = make_test_sales_order()
		waiting = {"doctype": "Gateway Refund", "payment_request": self.request.name, "status": "Pending"}
		waiting = frappe.get_doc(
			{**waiting, "amount": self.half, "refund_id": self.late, "reference": other.name}
		)
		waiting.insert(ignore_permissions=True)
		receipt = {"reference_no": self.request.order_ref, "payment_type": "Receive", "docstatus": 1}
		receipt = frappe.get_doc("Payment Entry", receipt)
		with refunds.order_money_lock(self.order.name):
			asked = refunds.ask_the_provider(self.order.name, receipt, self.half, besides=True)
		self.assertEqual((asked.status, asked.reference), ("Processed", self.order.name))
		self.assertNotEqual(asked.name, waiting.name)

	def test_an_unbooked_refund_of_another_order_is_settled_first(self):  # role-check: ok the shopper cancels
		self.give_back_unbooked(self.half)
		other = frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name})
		frappe.db.set_value("Gateway Refund", other, "reference", make_test_sales_order().name)
		self.act_as_shopper_of(self.order)
		with self.nothing_more_is_sent(), self.assertRaisesRegex(frappe.ValidationError, "Contact the store"):
			self.cancel()
		self.assertNotEqual(self.order.reload().status, "Closed")


class TestRefund(OrderPageCase):
	def refund(self, amount: float | None = None, **reviewed) -> str:
		return create_refund_payment_entry(self.order.name, amount, **reviewed)

	def read_page(self) -> dict:
		return get_sales_order_refund_status(self.order.name)

	def test_the_page_offers_to_write_it_down_and_sends_nothing(self):
		note = self.credit_half()
		self.act_as(COMMERA_ADMIN)
		self.give_back_unbooked(self.half)

		page = self.read_page()
		self.assertEqual((page["can_refund"], page["sent_by"]), (True, testing.TEST_GATEWAY))
		self.assertEqual((page["refundable_amount"], page["warning"]), (self.half, None))
		with self.nothing_more_is_sent():
			with self.assertRaisesRegex(frappe.ValidationError, "refund exactly that amount"):
				self.refund(self.half - 10)
			with self.assertRaisesRegex(frappe.ValidationError, "refund has changed"):
				self.refund(page["refundable_amount"], expected_version="another one")
			self.refund(page["refundable_amount"], expected_version=page["version"])
		self.assert_all_given_back(self.half)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", note, "outstanding_amount")), 0)

		self.act_as(COMMERA_ADMIN)
		page = self.read_page()
		self.assertNotIn("sent_by", page)
		self.assertAlmostEqual(page["refundable_amount"], self.half)

	def test_the_rest_goes_back_once_the_first_part_is_written(self):
		self.credit_half()
		self.act_as(COMMERA_ADMIN)
		self.meet_a_silence(lambda: self.refund(self.half))
		with self.the_provider_shows(self.half), self.nothing_more_is_sent():
			self.refund(self.half)
		self.refund()
		self.assert_all_given_back(self.half, self.half)
		self.assert_notes_are_paid()

	def test_a_whole_refund_makes_its_credit_note(self):
		self.give_back_unbooked(self.total)
		self.act_as(COMMERA_ADMIN)
		with self.nothing_more_is_sent():
			self.refund(expected_version=self.read_page()["version"])
		self.assert_all_given_back(self.total)
		self.assert_notes_are_paid()

	def test_a_part_without_a_credit_note_waits_for_it(self):
		self.give_back_unbooked(self.half)
		self.act_as(COMMERA_ADMIN)
		with self.assertRaisesRegex(frappe.ValidationError, "credit note"):
			self.refund()
		self.assertEqual(self.refunds_for(self.order), [])

	def test_confirmed_after_the_cancel_it_is_written(self):  # role-check: ok the shopper cancels
		self.act_as_shopper_of(self.order)
		testing.set_next_refund_status("Pending")
		cancel_shopper_order(self.order.name)
		self.act_as(COMMERA_ADMIN)
		self.assertIn("not confirmed", self.read_page()["doubt"])
		testing.send_refund_webhook(
			frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name}), "Processed"
		)
		self.act_as(COMMERA_ADMIN)
		with self.nothing_more_is_sent():
			self.refund(expected_version=self.read_page()["version"])
		self.assert_all_given_back(self.total)
		self.assert_notes_are_paid()

	def test_the_page_says_why_nobody_can_go_on(self):
		self.act_as(COMMERA_ADMIN)
		lost = self.meet_a_silence(self.refund)
		self.assertIn(lost.name, self.read_page()["doubt"])
		frappe.set_user(make_staff_user("Sales User"))
		self.assertNotIn("doubt", self.read_page())  # nothing of the money for who may not touch it


class TestTwoPayments(OrderPageCase):
	"""Half of it paid online, half by transfer."""

	def make_gateway_order(self, order):
		order, request = super().make_gateway_order(order)
		half = flt(order.grand_total) / 2
		receipt = {"reference_no": request.order_ref, "payment_type": "Receive", "docstatus": 1}
		with acting_as("head_accountant"):
			frappe.get_doc("Payment Entry", receipt).cancel()
		request.db_set("amount", half)
		invoice = frappe.get_doc("Sales Invoice", invoice_of(order))
		create_payment_entry(invoice, testing.TEST_GATEWAY, half, request.order_ref)
		create_payment_entry(invoice, "Cash", half, "ZZ-TRANSFER")
		return order.reload(), request

	def test_a_silence_is_not_paid_again_by_the_other_payment(self):
		self.credit_half()
		self.act_as(COMMERA_ADMIN)
		self.meet_a_silence(lambda: create_refund_payment_entry(self.order.name, self.half))
		page = get_sales_order_refund_status(self.order.name)
		for version in (None, page["version"]):
			with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):
				create_refund_payment_entry(self.order.name, self.half, expected_version=version)
		self.assertEqual(self.refunds_for(self.order), [])

	def test_money_gone_back_from_one_payment_is_not_written_on_the_other(self):
		note = self.credit_half()
		with acting_as("accountant"):  # the first return, in cash: the money paid online has nothing left
			entry = get_payment_entry("Sales Invoice", note, bank_account=CASH_ACCOUNT)
			entry.update({"reference_no": self.request.order_ref, "reference_date": nowdate()})
			entry.insert()
			entry.submit()
		self.credit_half()
		self.act_as(COMMERA_ADMIN)
		with gave_back_at("2999-01-01"), self.nothing_more_is_sent():
			page = get_sales_order_refund_status(self.order.name)
			self.assertNotIn("ask_amount", page)
			self.assertIn(self.request.order_ref, page["doubt"])
			with self.assertRaisesRegex(frappe.ValidationError, self.request.order_ref):
				create_refund_payment_entry(self.order.name, self.half, expected_version=page["version"])
		self.assertEqual([row.name for row in self.refunds_for(self.order)], [entry.name])


def gave_back_at(when):
	"""The provider gave money back by itself then. The payments app says it: its own tests are test_swiss_payments."""
	return patch.multiple(
		sent_refunds,
		went_back_by_itself=lambda _request: True,
		read_when_it_went_back=lambda _request: when,
	)


class TestWrittenByHand(OrderPageCase):
	"""An accountant paid a credit note by hand for the amount the provider gives back, or may have."""

	def setUp(self):
		super().setUp()
		self.by_hand = self.pay_by_hand(self.credit_half())

	def pay_by_hand(self, note: str) -> str:
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Invoice", note, bank_account=CASH_ACCOUNT)
			entry.update({"reference_no": "ZZ-BANK-SLIP", "reference_date": nowdate()})
			entry.insert()
			entry.submit()
		return entry.name

	def paid(self) -> set:
		return {row.name for row in self.refunds_for(self.order)}

	def test_other_money_is_written_once_the_page_has_said_so(self):
		self.give_back_unbooked(self.half)
		self.act_as(COMMERA_ADMIN)
		with self.assertRaisesRegex(frappe.ValidationError, "already shows a payment"):
			create_refund_payment_entry(self.order.name)
		page = get_sales_order_refund_status(self.order.name)
		self.assertIn(self.by_hand, page["warning"])
		self.credit_half()
		with self.nothing_more_is_sent():
			second = create_refund_payment_entry(self.order.name, expected_version=page["version"])
		self.assertEqual(self.paid(), {self.by_hand, second})
		self.assert_notes_are_paid()

	def test_a_cancel_does_not_choose_for_the_accountant(self):
		self.give_back_unbooked(self.half)
		self.act_as_shopper_of(self.order)
		with self.assertRaisesRegex(frappe.ValidationError, "Contact the store"):
			cancel_shopper_order(self.order.name)
		self.assertEqual(self.paid(), {self.by_hand})

	def test_a_provider_that_gave_all_back_is_not_booked_for_the_rest(self):
		"""A payment it gives back once: what a person wrote down since is that money, and no second one is on its way."""
		with gave_back_at("2000-01-01"):
			self.assertIsNone(sent_refunds.get_sent_refund(self.order.name))
			self.credit_half()
			self.act_as(COMMERA_ADMIN)
			with self.assertRaisesRegex(frappe.ValidationError, "give the rest back another way"):
				create_refund_payment_entry(self.order.name, self.half)
		self.assertEqual((self.paid(), self.gateway_refunds(self.request)), ({self.by_hand}, []))
