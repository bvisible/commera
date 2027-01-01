# //// Neoffice — added file (no upstream equivalent)
"""A transfer that paid two orders, beside other money of the one its buyer cancels: this order's part of the transfer goes
back once, and is said to the shop. The other order keeps its own."""

from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt, nowdate

from commera.api.admin.refunds import get_sales_order_refund_status
from commera.commera_b2b.customizations import FREED_AMOUNT_FIELD, SALES_ORDER_FIELD
from commera.commera_loyalty.cart import ADDED, CARD, TAKEN
from commera.commera_loyalty.orders import JOURNAL
from commera.orders import money_to_give_back
from commera.orders.refunds import cancel_shopper_order
from commera.platform.roles import COMMERA_ADMIN
from commera.tests import test_gift_card_orders as cards
from commera.tests import test_order_refunds as orders
from commera.tests.hidden_gateways import register_hidden_gateways
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_orders import acting_as, make_test_sales_order
from commera.tests.test_gift_cards import balance_of
from commera.tests.test_order_refunds import CASH_ACCOUNT

BELL = "commera.order_notice.ring"
ONLINE, TRANSFER, OWN = "ZZ-ONLINE", "ZZ-TRANSFER", "ZZ-OWN"


class TwoOrdersCase(IntegrationTestCase):
	ensure_mode_of_payment = orders.TestOrderRefunds.ensure_mode_of_payment
	act_as = orders.TestOrderRefunds.act_as
	act_as_shopper_of = orders.TestOrderRefunds.act_as_shopper_of
	second_order_of = orders.TestOrderRefunds.second_order_of

	def setUp(self):
		register_hidden_gateways(self.addCleanup)  # the test provider answers through one of them
		self.enterContext(testing.without_commits())  # the provider's calls commit: nothing of a test stays
		self.enterContext(patch("commera.shop_notices.get_team_language", return_value="en"))
		self.addCleanup(testing.reset)
		self.addCleanup(frappe.set_user, "Administrator")
		self.ensure_mode_of_payment(testing.TEST_GATEWAY)
		testing.configure_test_gateway()
		testing.reset()
		self.make_orders()

	def make_orders(self, **currency):
		self.first = make_test_sales_order(submit=False)
		self.first.update(currency)
		self.first.save(ignore_permissions=True)
		self.first.submit()
		self.second = self.second_order_of(self.first)
		self.total = flt(self.first.base_grand_total)  # the money below is counted in the books' currency
		self.half = self.total / 2

	def book(
		self, reference: str, shares: dict, account: str = CASH_ACCOUNT, papers: str = "Sales Order", **values
	):
		"""One payment received for each order's share, or each invoice's."""
		(paper, share), *others = shares.items()
		entry = get_payment_entry(papers, paper, party_amount=share, bank_account=account)
		for name, amount in others:
			owed = frappe.db.get_value(papers, name, "base_grand_total")
			line = {"reference_doctype": papers, "reference_name": name, "allocated_amount": amount}
			entry.append("references", line | {"total_amount": owed, "outstanding_amount": owed})
		entry.paid_amount = entry.received_amount = sum(shares.values())
		entry.update({"reference_no": reference, "reference_date": nowdate(), **values})
		with acting_as("accountant"):
			entry.insert()
			entry.submit()
		return entry

	def pay_online(self, amount: float, papers: str = "Sales Order", shares: dict | None = None):
		"""As checkout leaves it: the provider's request names the order, its money is an advance on it. `shares`: as the
		accountant may set it since."""
		reference = frappe.get_doc({"doctype": "ToDo", "description": "a transfer for two orders"}).insert()
		values = {"gateway": testing.TEST_GATEWAY, "amount": amount / flt(self.first.conversion_rate)}
		values.update(
			{"currency_code": self.first.currency, "ref_doctype": "ToDo", "ref_docname": reference.name}
		)
		self.request = frappe.get_doc({"doctype": "Gateway Payment Request", **values})
		self.request.insert(ignore_permissions=True)
		testing.pay(self.request.name)
		self.request.reload().db_set({"ref_doctype": "Sales Order", "ref_docname": self.first.name})
		self.first.db_set("custom_ecommerce_payment_mode", testing.TEST_GATEWAY)
		mode = {"mode_of_payment": testing.TEST_GATEWAY}
		return self.book(self.request.order_ref, shares or {self.first.name: amount}, papers=papers, **mode)

	def pay_both_by_transfer(self, share: float, reference: str = TRANSFER, **values):
		return self.book(reference, {self.first.name: share, self.second.name: self.total}, **values)

	def cancel(self, order=None) -> str:
		"""Its buyer cancels it. Returns what the shop is told."""
		self.act_as_shopper_of(order or self.first)
		with self.set_user(frappe.session.user), patch(BELL) as bell:
			cancel_shopper_order((order or self.first).name)
		frappe.set_user("Administrator")
		return bell.call_args.args[2]

	def cancel_as_the_books_fail(self):
		"""The provider has paid, and nothing is written."""
		with patch("commera.refunds.note_freed_money", side_effect=frappe.ValidationError):
			self.assertRaises(frappe.ValidationError, self.cancel)
		frappe.set_user("Administrator")
		self.assertEqual((self.first.reload().docstatus, self.given_back()), (1, []))
		self.assertEqual(self.sent_by_the_provider(), self.half)

	def refund(self, amount: float | None = None, order=None):
		self.act_as(COMMERA_ADMIN)
		with self.set_user(frappe.session.user):
			entry = create_refund_payment_entry((order or self.first).name, amount=amount)
		frappe.set_user("Administrator")
		return entry

	def press_refund(self):
		"""With the page read: what it warns of is seen."""
		page = self.read_page()
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(
			self.first.name, page["refundable_amount"], expected_version=page["version"]
		)
		frappe.set_user("Administrator")

	def take_the_order_off(self, received):
		with acting_as("accountant"):
			gesture = frappe.get_doc({"doctype": "Unreconcile Payment", "company": received.company})
			gesture.update({"voucher_type": received.doctype, "voucher_no": received.name})
			gesture.append(
				"allocations", {"reference_doctype": "Sales Order", "reference_name": self.first.name}
			)
			gesture.insert()
			gesture.submit()

	def give_back_at_the_desk(self, received, amount: float, rate: float = 1, **values):
		"""The accountant's own payment out: it bears the bank's reference, not the one of the payment it gives back."""
		back = frappe.copy_doc(received)
		back.update({"payment_type": "Pay", "paid_from": received.paid_to, "paid_to": received.paid_from})
		back.update({"paid_from_account_currency": received.paid_to_account_currency})
		back.update({"paid_to_account_currency": received.paid_from_account_currency})
		back.update({"source_exchange_rate": rate, "target_exchange_rate": 1, "docstatus": 0})
		back.update({"references": [], "paid_amount": amount / rate, "received_amount": amount})
		back.update({"reference_no": "ZZ-BY-HAND", SALES_ORDER_FIELD: self.first.name, **values})
		with acting_as("accountant"):
			back.insert()
			back.submit()

	def read_page(self, order=None) -> dict:
		self.act_as(COMMERA_ADMIN)
		page = get_sales_order_refund_status((order or self.first).name)
		frappe.set_user("Administrator")
		return page

	def read_home(self) -> dict:
		self.act_as(COMMERA_ADMIN)
		with patch.object(money_to_give_back, "SHOWN", 1000):
			told = money_to_give_back.list_for_the_home()["orders"]
		frappe.set_user("Administrator")
		return {row["name"]: flt(row["amount"]) for row in told}

	def given_back(self, order=None) -> list[tuple]:
		"""(the payment it gives back, how much) of each payment out written for the order."""
		filters = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: (order or self.first).name}
		rows = frappe.get_all("Payment Entry", filters, ["reference_no", "paid_amount"])
		online = getattr(self, "request", None) and self.request.order_ref
		return sorted(
			(ONLINE if row.reference_no == online else row.reference_no, flt(row.paid_amount)) for row in rows
		)

	def sent_by_the_provider(self) -> float:
		sent = {"payment_request": self.request.name, "status": ["!=", "Failed"]}
		return sum(frappe.get_all("Gateway Refund", sent, pluck="amount"))

	def assert_the_other_order_keeps_its_money(self):
		"""Cancelled in its turn, it gives back all it received, and no more."""
		self.assertEqual(flt(self.read_page(self.second)["refundable_amount"]), self.total)
		said = self.cancel(self.second)
		self.assertIn(f"{self.total:.2f} to give back", said)
		self.assertEqual(self.given_back(self.second), [(TRANSFER, self.total)])


class TestPaidOnlineToo(TwoOrdersCase):
	def test_its_part_of_the_transfer_goes_back_and_is_said(self):
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)

		said = self.cancel()

		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
		self.assertIn(f"{self.half:.2f} to give back", said)
		page = self.read_page()
		self.assertEqual(
			(page["can_refund"], page["to_give_back"], page["amount_refunded"]), (False, 0, self.total)
		)
		self.assertNotIn(self.first.name, self.read_home())

	def test_the_other_order_keeps_its_own(self):
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)
		self.cancel()

		self.assert_the_other_order_keeps_its_money()

	def test_paid_online_alone_nothing_is_left_to_send(self):
		self.pay_online(self.total)

		said = self.cancel()

		self.assertEqual(self.given_back(), [(ONLINE, self.total)])
		self.assertNotIn("to give back", said)

	def test_by_the_transfer_alone_it_is_written_once(self):
		self.pay_both_by_transfer(self.total)

		said = self.cancel()

		self.assertEqual(self.given_back(), [(TRANSFER, self.total)])
		self.assertIn(f"{self.total:.2f} to give back", said)
		self.assert_the_other_order_keeps_its_money()

	def test_what_the_merchant_gave_back_before_is_not_given_twice(self):
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)
		self.refund(self.half / 2)  # the provider's, the first of the two
		self.assertEqual(self.sent_by_the_provider(), self.half / 2)

		said = self.cancel()

		quarter = self.half / 2
		self.assertEqual(self.given_back(), [(ONLINE, quarter), (ONLINE, quarter), (TRANSFER, self.half)])
		self.assertIn(f"{self.half:.2f} to give back", said)

	def test_nor_what_the_accountant_gave_back_of_the_transfer(self):
		self.pay_online(self.half)
		transfer = self.pay_both_by_transfer(self.half)
		quarter = self.half / 2
		self.give_back_at_the_desk(transfer, quarter)

		said = self.cancel()

		self.assertEqual(
			self.given_back(), [("ZZ-BY-HAND", quarter), (ONLINE, self.half), (TRANSFER, quarter)]
		)
		self.assertIn(f"{quarter:.2f} to give back", said)

	def test_two_transfers_each_give_their_part(self):
		third = self.total / 3
		self.pay_online(third)
		self.pay_both_by_transfer(third)
		self.book(
			"ZZ-TRANSFER-2", {self.first.name: third, self.second_order_of(self.first).name: self.total}
		)

		said = self.cancel()

		self.assertEqual(self.given_back(), [(ONLINE, third), (TRANSFER, third), ("ZZ-TRANSFER-2", third)])
		self.assertIn(f"{third * 2:.2f} to give back", said)

	def test_cash_of_its_own_stays_to_give_back_beside_it(self):
		third = self.total / 3
		self.pay_online(third)
		self.pay_both_by_transfer(third)
		self.book(OWN, {self.first.name: third})

		said = self.cancel()

		self.assertEqual(self.given_back(), [(ONLINE, third), (TRANSFER, third)])
		self.assertIn(f"{third * 2:.2f} to give back", said)
		self.assertEqual(flt(self.read_page()["to_give_back"]), third)
		self.assertEqual(self.read_home().get(self.first.name), third)
		self.refund()
		self.assertEqual(self.given_back(), [(ONLINE, third), (OWN, third), (TRANSFER, third)])
		self.assertEqual((self.read_page()["to_give_back"], self.read_home().get(self.first.name)), (0, None))

	def test_the_transfer_came_first(self):
		"""The rest is the provider's to send back: the order says it, and Refund asks for it."""
		self.pay_both_by_transfer(self.half)
		self.pay_online(self.half)

		said = self.cancel()

		self.assertEqual(self.given_back(), [(TRANSFER, self.half)])
		self.assertIn(f"{self.total:.2f} to give back", said)
		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
		self.refund()
		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
		self.assert_the_other_order_keeps_its_money()

	def test_a_part_of_the_transfer_went_back_before(self):
		quarter = self.half / 2
		self.pay_both_by_transfer(self.half)
		self.pay_online(self.half)
		self.refund(quarter)  # by hand, off the transfer: the first of the two

		self.cancel()

		self.assertEqual(self.given_back(), [(TRANSFER, quarter), (TRANSFER, quarter)])
		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
		self.refund()
		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assert_the_other_order_keeps_its_money()

	def test_the_provider_that_refuses_leaves_all_as_it_was(self):
		self.pay_online(self.half)
		transfer = self.pay_both_by_transfer(self.half)
		testing.set_next_refund_status("Failed")
		with self.assertRaisesRegex(frappe.ValidationError, "Refund failed with status"):
			self.cancel()
		frappe.set_user("Administrator")

		self.assertEqual((self.first.reload().docstatus, self.given_back()), (1, []))
		self.assertEqual(flt(transfer.reload().get(FREED_AMOUNT_FIELD)), 0)

		testing.set_next_refund_status("Processed")
		self.cancel()

		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])

	def test_the_books_fail_once_the_provider_has_paid(self):
		"""The buyer cancels again: the provider is not asked twice, and each payment is written once."""
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)
		self.cancel_as_the_books_fail()

		said = self.cancel()

		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
		self.assertIn(f"{self.half:.2f} to give back", said)
		self.assertFalse(self.read_page()["can_refund"])

	def cancel_before_the_provider_confirms(self) -> str:
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)
		testing.set_next_refund_status("Pending")
		said = self.cancel()
		self.assertEqual(self.given_back(), [(TRANSFER, self.half)])
		self.assertIn(f"{self.half:.2f} to give back", said)
		return frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name})

	def test_the_provider_confirms_after_the_cancel(self):
		refund = self.cancel_before_the_provider_confirms()

		testing.send_refund_webhook(refund, "Processed")
		frappe.set_user("Administrator")
		self.refund()

		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
		self.assertFalse(self.read_page()["can_refund"])

	def test_the_provider_fails_after_the_cancel(self):
		"""What it did not send back stays the order's: the transfer's part does not hide it."""
		refund = self.cancel_before_the_provider_confirms()

		testing.send_refund_webhook(refund, "Failed")
		frappe.set_user("Administrator")

		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
		self.assertEqual(self.read_home().get(self.first.name), self.half)
		testing.set_next_refund_status("Processed")
		self.refund()
		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])

	def test_what_the_provider_gave_back_by_itself_is_written_beside_it(self):
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)
		quarter = self.half / 2
		testing.send_external_refund_webhook(self.request.name, quarter)
		frappe.set_user("Administrator")

		said = self.cancel()

		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, quarter), (ONLINE, quarter), (TRANSFER, self.half)])
		self.assertIn(f"{self.half:.2f} to give back", said)


class TestPaidInCashToo(TwoOrdersCase):
	"""No provider: what the cancel does not detach stays the order's, for the merchant to give back."""

	def assert_the_cash_is_still_owed(self, amount: float):
		"""The page, the home and Refund: once, and then no more."""
		self.assertEqual(flt(self.read_page()["to_give_back"]), amount)
		self.assertEqual(self.read_home().get(self.first.name), amount)
		before = self.given_back()
		self.refund()
		self.assertEqual(self.given_back(), sorted([*before, (OWN, amount)]))
		self.assertEqual(
			(self.read_page()["can_refund"], self.read_home().get(self.first.name)), (False, None)
		)

	def test_a_part_that_went_back_before_the_cancel_does_not_hide_the_cash(self):
		"""Nothing is left to write of the transfer: its payment out says so all the same."""
		self.pay_both_by_transfer(self.half)
		self.book(OWN, {self.first.name: self.half})
		self.refund(self.half)
		self.assertEqual(self.given_back(), [(TRANSFER, self.half)])

		said = self.cancel()

		self.assertIn(f"{self.half:.2f} to give back", said)
		self.assertEqual(self.given_back(), [(TRANSFER, self.half)])
		self.assert_the_cash_is_still_owed(self.half)
		self.assert_the_other_order_keeps_its_money()

	def test_nor_do_two_transfers_when_one_went_back_before(self):
		third = self.total / 3
		self.pay_both_by_transfer(third)
		self.book(
			"ZZ-TRANSFER-2", {self.first.name: third, self.second_order_of(self.first).name: self.total}
		)
		self.book(OWN, {self.first.name: third})
		self.refund(third)

		said = self.cancel()

		self.assertIn(f"{third * 2:.2f} to give back", said)
		self.assertEqual(self.given_back(), [(TRANSFER, third), ("ZZ-TRANSFER-2", third)])
		self.assert_the_cash_is_still_owed(third)

	def test_two_transfers_of_one_reference_go_back_by_their_own_modes(self):
		"""A bank may give two payments the same reference."""
		third, modes = self.total / 3, ["ZZ Bank", "ZZ Post"]
		others = [self.second, self.second_order_of(self.first)]
		for mode, other in zip(modes, others, strict=True):
			self.ensure_mode_of_payment(mode)
			self.book(TRANSFER, {self.first.name: third, other.name: self.total}, mode_of_payment=mode)
		self.book(OWN, {self.first.name: third})

		said = self.cancel()

		self.assertIn(f"{self.total:.2f} to give back", said)
		self.assertEqual(self.given_back(), [(TRANSFER, third), (TRANSFER, third)])
		written = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: self.first.name}
		self.assertEqual(sorted(frappe.get_all("Payment Entry", written, pluck="mode_of_payment")), modes)
		self.assert_the_cash_is_still_owed(third)

	def test_whichever_came_first(self):
		for transfer_first in (True, False):
			with self.subTest(transfer_first=transfer_first):
				self.make_orders()
				gestures = [
					lambda: self.pay_both_by_transfer(self.half),
					lambda: self.book(OWN, {self.first.name: self.half}),
				]
				for pay in gestures if transfer_first else reversed(gestures):
					pay()

				said = self.cancel()

				self.assertIn(f"{self.total:.2f} to give back", said)
				if self.read_page()["can_refund"]:
					self.refund()
				self.assertEqual(sum(amount for _paid_with, amount in self.given_back()), self.total)
				self.assertFalse(self.read_page()["can_refund"])
				self.assert_the_other_order_keeps_its_money()

	def test_what_the_accountant_gave_back_is_not_given_twice(self):
		quarter = self.half / 2
		for transfer_first in (True, False):
			with self.subTest(transfer_first=transfer_first):
				self.make_orders()
				if transfer_first:
					transfer = self.pay_both_by_transfer(self.half)
				self.book(OWN, {self.first.name: self.half})
				if not transfer_first:
					transfer = self.pay_both_by_transfer(self.half)
				self.give_back_at_the_desk(transfer, quarter)

				said = self.cancel()

				self.assertIn(f"{self.total - quarter:.2f} to give back", said)
				if self.read_page()["can_refund"]:
					self.refund()
				self.assertEqual(sum(amount for _paid_with, amount in self.given_back()), self.total)
				self.assertFalse(self.read_page()["can_refund"])
				self.assert_the_other_order_keeps_its_money()

	def test_cash_for_both_and_cash_of_its_own(self):
		"""Cash bears no reference: the two would read as one payment."""
		self.book("", {self.first.name: self.half, self.second.name: self.total}, reference_date=None)
		self.book("", {self.first.name: self.half}, reference_date=None)

		said = self.cancel()

		self.assertIn(f"{self.total:.2f} to give back", said)
		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
		self.refund()
		self.assertEqual(sum(amount for _paid_with, amount in self.given_back()), self.total)
		self.assertFalse(self.read_page()["can_refund"])
		self.assertEqual(flt(self.read_page(self.second)["refundable_amount"]), self.total)


class TestOnlineForBothOrders(TwoOrdersCase):
	"""The accountant may set one payment online against two orders."""

	def pay_both_online(self):
		self.pay_online(
			self.half + self.total, shares={self.first.name: self.half, self.second.name: self.total}
		)

	def test_the_provider_gives_its_part_back_and_the_cash_stays_to_give_back(self):
		self.pay_both_online()
		self.book(OWN, {self.first.name: self.half})

		said = self.cancel()

		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half)])
		self.assertIn(f"{self.half:.2f} to give back", said)
		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
		self.assertEqual(self.read_home().get(self.first.name), self.half)
		self.refund()
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (OWN, self.half)])
		self.assertFalse(self.read_page()["can_refund"])

	def test_the_books_fail_once_the_provider_has_paid(self):
		"""The buyer cancels again: the provider is not asked twice, whichever order its request names."""
		for named in ("first", "second"):
			with self.subTest(named=named):
				self.make_orders()
				self.pay_both_online()
				self.request.db_set("ref_docname", getattr(self, named).name)
				self.book(OWN, {self.first.name: self.half})
				self.cancel_as_the_books_fail()

				said = self.cancel()

				self.assertEqual(self.sent_by_the_provider(), self.half)
				self.assertEqual(self.given_back(), [(ONLINE, self.half)])
				self.assertIn(f"{self.half:.2f} to give back", said)
				self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
				self.refund()
				self.assertEqual(self.given_back(), [(ONLINE, self.half), (OWN, self.half)])
				self.assertFalse(self.read_page()["can_refund"])

	def test_the_books_fail_beside_a_transfer_of_the_same_amount(self):
		for named in ("first", "second"):
			with self.subTest(named=named):
				self.make_orders()
				self.pay_both_online()
				self.request.db_set("ref_docname", getattr(self, named).name)
				other = self.second_order_of(self.first)
				self.book(TRANSFER, {self.first.name: self.half, other.name: self.total})
				self.cancel_as_the_books_fail()

				said = self.cancel()

				self.assertEqual(self.sent_by_the_provider(), self.half)
				self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
				self.assertIn(f"{self.half:.2f} to give back", said)
				self.assertFalse(self.read_page()["can_refund"])

	def test_the_provider_gave_back_more_than_its_part_by_itself(self):
		"""All the order's money, the cash too, on the only payment the provider holds: nothing is left to give back."""
		for when in ("before the cancel", "after it", "asked at the desk before it"):
			with self.subTest(when=when):
				self.make_orders()
				self.pay_both_online()
				self.book(OWN, {self.first.name: self.half})
				if when == "after it":
					self.cancel()
					testing.send_external_refund_webhook(self.request.name, self.half)
				elif when == "before the cancel":
					testing.send_external_refund_webhook(self.request.name, self.total)
				else:  # and the books failed
					request = frappe.get_doc("Gateway Payment Request", self.request.name)
					request.create_refund(self.total, reference=self.first.name)
				frappe.set_user("Administrator")
				self.refund() if when == "after it" else self.cancel()

				self.assertEqual(self.sent_by_the_provider(), self.total)
				self.assertEqual(sum(amount for _paid_with, amount in self.given_back()), self.total)
				self.assertEqual(
					(self.read_page()["can_refund"], self.read_home().get(self.first.name)), (False, None)
				)

	def test_the_merchant_sends_its_part_at_the_providers_once_it_is_cancelled(self):
		"""The cancel wrote this part as given back by hand, for the shop to send: that is how it was sent, or it is other money."""
		for is_the_same in (True, False):
			with self.subTest(is_the_same=is_the_same):
				self.make_orders()
				self.book(OWN, {self.first.name: self.half})
				self.pay_both_online()
				self.cancel()
				self.assertEqual(self.given_back(), [(ONLINE, self.half)])
				testing.send_external_refund_webhook(self.request.name, self.half)
				frappe.set_user("Administrator")
				self.assertIn("already shows a payment of", self.read_page()["warning"] or "")
				if is_the_same:
					written = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: self.first.name}
					with acting_as("head_accountant"):
						frappe.get_doc("Payment Entry", written).cancel()

				self.press_refund()

				self.assertEqual(self.sent_by_the_provider(), self.half)
				if is_the_same:
					self.assertEqual(self.given_back(), [(ONLINE, self.half)])
					self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
					self.refund()
				self.assertEqual(sum(amount for _paid_with, amount in self.given_back()), self.total)
				self.assertFalse(self.read_page()["can_refund"])

	def test_what_the_other_order_freed_is_not_this_ones(self):
		"""Its payout does not say what it freed (written by hand under another reference, since)."""
		self.pay_both_online()
		self.book(OWN, {self.first.name: self.half})
		self.cancel(self.second)
		written = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: self.second.name}
		frappe.db.set_value("Payment Entry", written, FREED_AMOUNT_FIELD, 0)
		testing.send_external_refund_webhook(self.request.name, self.total)
		frappe.set_user("Administrator")

		self.cancel()

		self.assertEqual(self.given_back(), [(ONLINE, self.total)])
		page = self.read_page()
		self.assertEqual((page["can_refund"], self.read_home().get(self.first.name)), (False, None))

	def test_a_part_already_sent_back_is_taken_off_once(self):
		"""The provider's own limit counts it too."""
		self.pay_both_online()
		self.request.db_set("ref_docname", self.second.name)
		self.book(OWN, {self.first.name: self.half})
		self.refund(self.total, order=self.second)
		sent = self.half / 3 * 2
		request = frappe.get_doc("Gateway Payment Request", self.request.name)
		request.create_refund(sent, reference=self.first.name)  # and the books failed

		self.cancel()

		self.assertEqual(self.sent_by_the_provider(), self.total + self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half - sent), (ONLINE, sent)])
		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)

	def test_the_provider_confirms_after_the_cancel(self):
		"""Its payment is out of the order's reach when the refund is written: it does not hide the cash."""
		for named in ("first", "second"):
			with self.subTest(named=named):
				self.make_orders()
				self.pay_both_online()
				self.request.db_set("ref_docname", getattr(self, named).name)
				self.book(OWN, {self.first.name: self.half})
				testing.set_next_refund_status("Pending")
				self.cancel()
				self.assertEqual(self.given_back(), [])
				refund = frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name})
				testing.send_refund_webhook(refund, "Processed")
				frappe.set_user("Administrator")

				self.refund()

				self.assertEqual(self.sent_by_the_provider(), self.half)
				self.assertEqual(self.given_back(), [(ONLINE, self.half)])
				self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
				self.refund()
				self.assertEqual(self.given_back(), [(ONLINE, self.half), (OWN, self.half)])
				self.assertFalse(self.read_page()["can_refund"])

	def test_the_payout_of_the_transfer_is_amended_meanwhile(self):
		"""With the bank's reference: it still gives back the transfer, not the payment the provider confirms later."""
		part = self.total / 3
		self.pay_online(part + self.total, shares={self.first.name: part, self.second.name: self.total})
		other = self.second_order_of(self.first)
		self.book(TRANSFER, {self.first.name: part, other.name: self.total})
		self.book(OWN, {self.first.name: part})
		testing.set_next_refund_status("Pending")
		self.cancel()
		self.assertEqual(self.given_back(), [(TRANSFER, part)])
		with acting_as("head_accountant"):
			written = {"payment_type": "Pay", "docstatus": 1, SALES_ORDER_FIELD: self.first.name}
			payout = frappe.get_doc("Payment Entry", written)
			payout.cancel()
			again = frappe.copy_doc(payout)
			again.update({"amended_from": payout.name, "docstatus": 0, "reference_no": "ZZ-BANK"})
			again.insert()
			again.submit()
		refund = frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name})
		testing.send_refund_webhook(refund, "Processed")
		frappe.set_user("Administrator")

		self.refund()

		self.assertEqual(self.given_back(), [("ZZ-BANK", part), (ONLINE, part)])
		self.assertEqual(flt(self.read_page()["to_give_back"]), part)

	def test_beside_cash_that_came_first_its_part_is_given_back_by_hand(self):
		"""A cancel asks one provider, for the first payment: this one is not asked behind the merchant's back."""
		self.book(OWN, {self.first.name: self.half})
		self.pay_both_online()

		said = self.cancel()

		self.assertEqual(self.sent_by_the_provider(), 0)
		self.assertEqual(self.given_back(), [(ONLINE, self.half)])
		self.assertIn(f"{self.total:.2f} to give back", said)
		self.refund()
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (OWN, self.half)])
		self.assertEqual(self.sent_by_the_provider(), 0)

		self.cancel(self.second)

		self.assertEqual(self.sent_by_the_provider(), self.total)
		self.assertFalse(self.read_page()["can_refund"])
		self.assertFalse(self.read_page(self.second)["can_refund"])


class TestInTwoCurrencies(TwoOrdersCase):
	def test_an_order_in_another_currency_than_the_books(self):
		self.make_orders(currency="EUR", conversion_rate=1.1)
		self.pay_online(self.half)
		self.pay_both_by_transfer(self.half)

		said = self.cancel()

		self.assertEqual(self.sent_by_the_provider(), flt(self.first.grand_total) / 2)
		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
		self.assertIn(f"{flt(self.first.grand_total) / 2:.2f} to give back", said)
		self.assertFalse(self.read_page()["can_refund"])

	def pay_both_in_euros(self):
		"""Two of the books' currency for a euro, on an account in euros."""
		values = {"account_name": "ZZ Euros", "account_type": "Bank", "account_currency": "EUR"}
		values.update(
			frappe.db.get_value("Account", CASH_ACCOUNT, ["company", "parent_account"], as_dict=True)
		)
		account = frappe.get_doc({"doctype": "Account", **values}).insert(ignore_permissions=True).name
		euros = {"paid_to": account, "paid_to_account_currency": "EUR", "target_exchange_rate": 2}
		return self.pay_both_by_transfer(self.half, received_amount=(self.half + self.total) / 2, **euros)

	def test_a_transfer_that_crossed_currencies_is_said_before_the_provider_is_asked(self):
		"""Refund cannot write it, the desk does: a cancel that went on would leave it unsaid."""
		self.pay_online(self.half)
		transfer = self.pay_both_in_euros()

		with self.assertRaisesRegex(frappe.ValidationError, "Contact the store"):
			self.cancel()
		self.act_as(COMMERA_ADMIN)  # an order the merchant placed
		self.first.db_set("owner", frappe.session.user)
		with self.set_user(frappe.session.user):
			with self.assertRaisesRegex(frappe.ValidationError, f"{transfer.name} is in two currencies"):
				cancel_shopper_order(self.first.name)
		frappe.set_user("Administrator")

		self.assertEqual((self.first.reload().docstatus, self.given_back()), (1, []))
		self.assertEqual(self.sent_by_the_provider(), 0)

		self.take_the_order_off(transfer)
		self.give_back_at_the_desk(transfer, self.half, rate=2, **{SALES_ORDER_FIELD: None})
		with self.set_user(frappe.db.get_value("Sales Order", self.first.name, "owner")):
			cancel_shopper_order(self.first.name)

		self.assertEqual(self.sent_by_the_provider(), self.half)
		self.assertEqual(self.given_back(), [(ONLINE, self.half)])
		self.assertFalse(self.read_page()["can_refund"])


class TestWhoCancels(TwoOrdersCase):
	def test_who_may_not_pay_cancels_an_order_already_given_back(self):
		"""Nothing is left to write: a permission to record payments is not asked for."""
		self.pay_both_by_transfer(self.total)
		self.refund(self.total)
		with acting_as("sales_user"):
			self.first.db_set("owner", frappe.session.user)
			cancel_shopper_order(self.first.name)

		self.assertEqual(self.first.reload().docstatus, 2)
		self.assertEqual(self.given_back(), [(TRANSFER, self.total)])
		self.assertFalse(self.read_page()["can_refund"])


class TestAnInvoicedOrder(TwoOrdersCase):
	def bill(self, order):
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()
			invoice.submit()
		return invoice.name

	def test_its_credit_note_waits_for_the_part_of_the_transfer(self):
		first, second = self.bill(self.first), self.bill(self.second)
		self.pay_online(self.half, "Sales Invoice", {first: self.half})
		self.book(TRANSFER, {first: self.half, second: self.total}, papers="Sales Invoice")

		said = self.cancel()

		self.assertIn(f"{self.half:.2f} to give back", said)
		self.assertEqual(self.given_back(), [(ONLINE, self.half)])
		self.assertEqual(flt(self.read_page()["to_give_back"]), self.half)
		self.assertEqual(self.read_home().get(self.first.name), self.half)

		self.refund()

		self.assertEqual(self.given_back(), [(ONLINE, self.half), (TRANSFER, self.half)])
		self.assertEqual((self.read_page()["to_give_back"], self.read_home().get(self.first.name)), (0, None))
		self.assertEqual(flt(self.read_page(self.second)["refundable_amount"]), self.total)


class TestBesideAGiftCard(cards.GiftCardOrderCase):
	sold_without_vat = cards.TestGiftCardAsPayment.sold_without_vat
	cancel_as_its_shopper = cards.TestGiftCardAsPayment.cancel_as_its_shopper
	book, given_back = TwoOrdersCase.book, TwoOrdersCase.given_back

	def setUp(self):
		self.enterContext(testing.without_commits())
		orders.TestOrderRefunds.ensure_mode_of_payment(cards.GATEWAY)
		super().setUp()

	@classmethod
	def setUpClass(cls):
		cards.TestGiftCardAsPayment.ensure_origin_fields()
		super().setUpClass()

	def test_the_card_takes_its_own_part_and_the_transfer_the_rest(self):
		card = self.sold_without_vat(30)
		self.first = self.place(card)
		rest = self.total() - 30
		self.second = frappe.copy_doc(self.first)  # without the card
		self.second.update(dict.fromkeys((CARD, TAKEN, ADDED, JOURNAL)))
		for row in self.second.items:
			row.update({"prevdoc_docname": None, "quotation_item": None})
		self.second.insert(ignore_permissions=True).submit()
		self.second.reload()
		owed = flt(self.second.base_grand_total) - flt(self.second.advance_paid)
		shares = {self.first.name: rest, self.second.name: owed}
		self.book(TRANSFER, shares, account=cards.hooks.DEFAULT_CASH_ACCOUNT)

		self.cancel_as_its_shopper(self.first)

		self.assertEqual(balance_of(card), 30)
		self.assertEqual(self.given_back(), [(TRANSFER, rest)])
