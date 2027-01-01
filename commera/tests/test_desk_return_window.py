# //// Neoffice — added file (no upstream equivalent)
"""The ERP's returns window on a web order, both apps for real: one credit note, money that leaves through the provider or is
said not to have left, and an ordinary sale left as it was. Needs neoffice_theme: skipped where it is not installed."""

from importlib.util import find_spec
from inspect import signature
from unittest import SkipTest
from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from erpnext.accounts.doctype.payment_entry import payment_entry
from frappe.utils.data import flt

from commera import refunds
from commera.account_papers import read_kept_credit
from commera.api.admin.orders import get_order
from commera.commera_payment_gateways.connectors import get_gateway_class
from commera.orders.return_requests import RECEIVED
from commera.orders.store_returns import DESK_WINDOW, answer
from commera.platform.compat import make_sales_invoice
from commera.tests import test_order_refunds
from commera.tests.test_account_papers import bill, pay, ship
from commera.tests.test_admin_orders import ITEM_RATE, make_test_sales_order
from commera.tests.test_desk_returns import DeskCase
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_return_requests import keep_in_stock

RECORD = "Customer Return"


def as_our_erpnext(get_payment_entry):
	"""Our ERPNext takes a reference and a mode of payment here; the stock one is given them after."""
	if "reference_no" in signature(get_payment_entry).parameters:
		return get_payment_entry

	def get(*args, reference_no=None, mode_of_payment=None, **kwargs):
		entry = get_payment_entry(*args, **kwargs)
		entry.update({"reference_no": reference_no, "mode_of_payment": mode_of_payment})
		return entry

	return get


class WindowCase(DeskCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if "neoffice_theme" not in frappe.get_installed_apps() or not find_spec(DESK_WINDOW):
			raise SkipTest("needs neoffice_theme")
		cls.window = frappe.get_module(DESK_WINDOW)

	def setUp(self):
		super().setUp()
		if not hasattr(self.window, "_shop_return"):
			self.skipTest("this neoffice_theme does not ask the shop")
		self.enterContext(patch.object(self.window, "_commit", lambda: None))
		get_entry = as_our_erpnext(payment_entry.get_payment_entry)
		self.enterContext(patch.object(payment_entry, "get_payment_entry", get_entry))
		self.make_cash(self.order.company)

	def make_cash(self, company):
		"""An instance set up in French has none by this name."""
		accounts = {"company": company, "account_type": "Cash", "is_group": 0}
		cash = (
			frappe.get_doc("Mode of Payment", "Cash") if frappe.db.exists("Mode of Payment", "Cash") else None
		)
		cash = cash or frappe.new_doc("Mode of Payment", mode_of_payment="Cash", type="Cash")
		if any(row.company == company and row.default_account for row in cash.accounts):
			return
		cash.append(
			"accounts", {"company": company, "default_account": frappe.db.get_value("Account", accounts)}
		)
		cash.save(ignore_permissions=True)

	def lines(self, note=None, qty=1):
		row = (note or self.note).items[0].name
		return [{"row": row, "qty": qty, "reason": "Did not suit"}]

	def record(self, note=None, qty=1, client_op_id=None, **more):
		return self.window.record_return(
			delivery_note=(note or self.note).name,
			lines=self.lines(note, qty),
			basis="Counted",
			client_op_id=client_op_id or frappe.generate_hash(length=10),
			**more,
		)

	def credit_notes(self, order=None) -> list:
		filters = {"customer": (order or self.order).customer, "is_return": 1, "docstatus": 1}
		return frappe.get_all("Sales Invoice", filters, pluck="name")

	def pay_back_online(self, **more):
		return self.record(money="refund", mode_of_payment=testing.TEST_GATEWAY, **more)


class TestAWebOrderInTheWindow(WindowCase):
	def test_an_accepted_return_is_received_credited_once_and_paid_back_online(self):
		"""Played by the shop's own admin, whose only role is the shop's."""
		self.pay_online()
		self.ask(word="The handle is broken")
		frappe.set_user(self.admin)
		request = answer(self.get_request().name, True)
		context = self.window.get_return_context(delivery_note=self.note.name, request=request.name)
		self.assertEqual(context["asked"]["lines"][0]["reason"], "Damaged")
		self.assertEqual(context["online_refund"]["mode_of_payment"], testing.TEST_GATEWAY)
		preview = self.window.preview_return(delivery_note=self.note.name, lines=self.lines())
		self.assertEqual((preview["case"], flt(preview["give"])), ("refund", ITEM_RATE))

		done = self.pay_back_online()

		self.assertEqual((done["money"], done["left_to_give"]), ("Refunded", 0))
		self.assertEqual(self.credit_notes(), [done["credit_note"]])
		self.assertEqual([flt(row.amount) for row in self.gateway_refunds(self.request)], [ITEM_RATE])
		self.assertEqual(frappe.db.get_value(RECORD, done["record"], "money"), "Refunded")
		request.reload()
		self.assertEqual((request.status, request.credit_note), (RECEIVED, done["credit_note"]))

	def test_the_orders_page_opens_the_record_of_the_return(self):
		if not frappe.get_hooks("neo_after_a_return"):
			self.skipTest("this neoffice_theme does not say what follows a return")
		done = self.record()
		frappe.set_user(self.accountant)  # who reads the ERP's returns too
		[note] = get_order(self.order.name)["returns"]["notes"]
		self.assertEqual((note.docstatus, note.record), (1, done["record"]))

	def test_a_provider_that_refuses_leaves_the_return_written_and_the_money_owed(self):
		self.pay_online()
		frappe.set_user(self.admin)
		testing.set_next_refund_status("Failed")
		# The rollback of a refusal comes after the return is committed; here nothing is.
		with patch.object(frappe.db, "rollback"):
			done = self.pay_back_online()
		self.assertEqual((done["money"], done["payment_entry"]), ("To refund", None))
		self.assertIn("Refund failed", done["refund_refused"])
		self.assertEqual(frappe.db.get_value(RECORD, done["record"], "money"), "To refund")
		self.assertEqual(self.payouts(), [])

		testing.set_next_refund_status("Processed")
		later = self.window.settle_credit(done["credit_note"], "refund", testing.TEST_GATEWAY)
		self.assertEqual(later["money"], "Refunded")
		self.assertEqual(self.payouts(), [later["payment_entry"]])

	def test_the_providers_mode_is_never_paid_by_hand(self):
		self.pay_online()
		context = self.window.get_return_context(delivery_note=self.note.name)
		self.assertNotIn(testing.TEST_GATEWAY, [mode["name"] for mode in context["modes_of_payment"]])
		with patch.object(self.window, "_refund", side_effect=AssertionError("paid by hand")):
			self.assertEqual(self.pay_back_online()["money"], "Refunded")

	def test_two_returns_credit_and_give_back_the_whole_sale_once(self):
		self.pay_online()
		frappe.set_user(self.admin)
		for _piece in range(2):
			self.assertEqual(self.pay_back_online()["money"], "Refunded")
		self.assertEqual(len(self.credit_notes()), 2)
		self.assertEqual([flt(row.amount) for row in self.gateway_refunds(self.request)], [ITEM_RATE] * 2)

	def test_money_kept_as_credit_stays_kept_when_the_next_return_is_paid_back(self):
		self.pay_online()
		kept = self.record(money="credit")
		paid = self.pay_back_online()
		self.assertEqual((kept["money"], paid["money"]), ("Kept as credit", "Refunded"))
		self.assertEqual(frappe.db.get_value(RECORD, kept["record"], "money"), "Kept as credit")
		self.assertEqual([self.owed(done) for done in (kept, paid)], [ITEM_RATE, 0])
		notes = [kept["credit_note"], paid["credit_note"]]
		self.assertEqual(read_kept_credit(notes), {kept["credit_note"]}, "the shop reads the same word")

	def owed(self, done) -> float:
		return -flt(frappe.db.get_value("Sales Invoice", done["credit_note"], "outstanding_amount"))

	def test_money_given_back_by_hand_shows_on_the_order(self):
		"""An order paid by transfer: the window pays, the shop's page says refunded."""
		invoice = bill(self.order)
		test_order_refunds.create_payment_entry(invoice, "Cash", flt(invoice.grand_total), "ZZ-TRANSFER")
		self.assert_paid_by_hand()

	def test_money_a_provider_took_may_go_back_by_hand_and_the_provider_is_not_asked(self):
		self.pay_online()
		self.assert_paid_by_hand()
		self.assertEqual(self.gateway_refunds(self.request), [])

	def assert_paid_by_hand(self):
		done = self.record(money="refund", mode_of_payment="Cash")
		self.assertEqual(done["money"], "Refunded")
		frappe.set_user(self.admin)
		page = get_order(self.order.name)
		self.assertEqual(page["refunded_amount"], ITEM_RATE)
		self.assertEqual(page["payment_state"]["key"], "partially_refunded")

	def test_an_order_not_paid_yet_owes_less_and_no_money_is_asked_for(self):
		invoice = bill(self.order)
		frappe.set_user(self.admin)
		done = self.record()
		self.assertEqual((done["money"], done["credit"]), ("Settled", ITEM_RATE))
		due = frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")
		self.assertEqual(flt(due), flt(invoice.grand_total) - ITEM_RATE)

	def test_money_decided_later_is_offered_the_provider_on_the_record(self):
		self.pay_online()
		done = self.record(money="later")
		record = frappe.get_doc(RECORD, done["record"])
		record.run_method("onload")
		self.assertEqual(record.get("__onload")["online_refund"]["mode_of_payment"], testing.TEST_GATEWAY)


class TestWhatTheProviderDidNotSettle(WindowCase):
	"""The window after an answer that is neither yes nor no: nothing is paid twice, and the person is told."""

	def pay_back_unsettled(self):
		# The rollback comes after the return is committed; here nothing is.
		with patch.object(frappe.db, "rollback"):
			return self.pay_back_online()

	def assert_only_the_provider_can_settle(self, done, blocked: bool):
		self.assertEqual((done["money"], done["payment_entry"]), ("To refund", None))
		self.assertNotIn("refund_refused", done)
		self.assertEqual(self.payouts(), [])
		context = self.window.get_return_context(delivery_note=self.note.name)
		self.assertEqual(context["modes_of_payment"], [])
		self.assertEqual(bool(context["online_refund"]["blocked"]), blocked)
		for choice in (("refund", "Cash"), ("credit",)):
			with self.subTest(choice=choice), self.assertRaises(frappe.ValidationError):
				self.window.settle_credit(done["credit_note"], *choice)
		self.assertEqual(frappe.db.get_value(RECORD, done["record"], "money"), "To refund")
		self.assertEqual(self.payouts(), [])

	def assert_settled_once(self, done):
		later = self.window.settle_credit(done["credit_note"], "refund", testing.TEST_GATEWAY)
		self.assertEqual((later["money"], later["left_to_give"]), ("Refunded", 0))
		self.assertEqual(self.payouts(), [later["payment_entry"]])
		self.assertEqual([flt(row.amount) for row in self.gateway_refunds(self.request)], [ITEM_RATE])

	def test_a_refund_not_confirmed_is_said_and_written_once_confirmed(self):
		self.pay_online()
		frappe.set_user(self.accountant)
		testing.set_next_refund_status("Pending")
		done = self.pay_back_unsettled()
		self.assertIn("not confirmed", done["refund_sent"])
		self.assert_only_the_provider_can_settle(done, blocked=True)
		with self.assertRaisesRegex(frappe.ValidationError, "not confirmed"):
			self.window.settle_credit(done["credit_note"], "refund", testing.TEST_GATEWAY)

		refund = frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name})
		testing.send_refund_webhook(refund, "Processed")
		frappe.set_user(self.accountant)
		self.assert_settled_once(done)

	def test_money_that_left_before_the_books_failed_is_said_and_only_written_down(self):
		self.pay_online()
		frappe.set_user(self.accountant)
		closed = frappe.ValidationError("The period is closed")
		with patch("commera.orders.refunds.submit_refund_payment_entry", side_effect=closed):
			done = self.pay_back_unsettled()
		self.assertRegex(done["refund_sent"], "money was sent.*period is closed")
		self.assert_only_the_provider_can_settle(done, blocked=False)
		with (
			patch("commera.orders.sent_refunds.submit_refund_payment_entry", side_effect=closed),
			patch.object(frappe.db, "rollback"),
			self.assertRaisesRegex(frappe.ValidationError, "money was sent.*period is closed"),
		):
			self.window.settle_credit(done["credit_note"], "refund", testing.TEST_GATEWAY)
		self.assert_settled_once(done)

	def test_a_provider_that_never_answered_is_not_said_to_have_refused(self):
		self.pay_online()
		frappe.set_user(self.accountant)
		gateway = get_gateway_class(testing.TEST_GATEWAY)
		with patch.object(gateway, "refund_payment", side_effect=TimeoutError("no answer")):
			done = self.pay_back_unsettled()
		self.assertIn("gave no clear answer", done["refund_sent"])
		self.assert_only_the_provider_can_settle(done, blocked=True)

	def test_a_refusal_is_not_hidden_by_what_was_sent_for_another_return(self):
		self.pay_online()
		frappe.set_user(self.accountant)
		first = self.record(money="later")
		self.sent_refund(status="Processed", refund_id="ZZ-FIRST", reference=first["credit_note"])
		with patch.object(frappe.db, "rollback"):
			second = self.pay_back_online()
		self.assertNotIn("refund_sent", second)
		self.assertIn("already given back", second["refund_refused"])
		self.assertEqual(self.payouts(), [])

	def test_a_new_return_is_not_paid_while_another_refund_is_unanswered(self):
		self.pay_online()
		self.sent_refund()
		frappe.set_user(self.accountant)
		for mode in (testing.TEST_GATEWAY, "Cash"):
			with (
				self.subTest(mode=mode),
				self.assertRaisesRegex(frappe.ValidationError, "gave no clear answer"),
			):
				self.record(money="refund", mode_of_payment=mode)
		with self.assertRaisesRegex(frappe.ValidationError, "gave no clear answer"):
			self.record(money="credit")
		self.assertEqual(self.record(money="later")["money"], "To refund")
		self.assertEqual(self.payouts(), [])

	def test_the_same_click_twice_writes_and_pays_once(self):
		self.pay_online()
		frappe.set_user(self.accountant)
		again = {"money": "refund", "mode_of_payment": testing.TEST_GATEWAY, "client_op_id": "ZZ-TWICE"}
		first, second = (self.record(**again) for _click in range(2))
		self.assertEqual(first, second)
		self.assertEqual((len(self.credit_notes()), len(self.payouts())), (1, 1))

	def test_the_orders_page_waits_while_the_window_writes(self):
		self.pay_online()
		frappe.set_user(self.accountant)
		held = []
		write = self.window._write_return
		read = self.window._give_back_online

		def seen(do):
			return lambda *args: held.append(refunds.is_held(self.order.name)) or do(*args)

		with (
			patch.object(self.window, "_write_return", seen(write)),
			patch.object(self.window, "_give_back_online", seen(read)),
		):
			done = self.pay_back_online()
		self.assertEqual((held, done["money"]), ([True, True], "Refunded"))
		self.assertFalse(refunds.is_held(self.order.name))
		held.clear()
		with patch.object(self.window, "_decide", seen(lambda *args: {})):
			self.window.settle_credit(done["credit_note"], "refund", "Cash")
		self.assertEqual(held, [True])


class TestWhoTakesTheGoodsBack(WindowCase):
	def test_someone_of_the_warehouse_leaves_the_credit_note_written_and_the_money_open(self):
		"""The shop credited what came back whoever received it: the window does too, and pays nothing."""
		self.pay_online()
		frappe.set_user(make_staff_user("Stock User"))
		context = self.window.get_return_context(delivery_note=self.note.name)
		self.assertFalse(context["permissions"]["see_invoice"])
		preview = self.window.preview_return(delivery_note=self.note.name, lines=self.lines())
		self.assertEqual(preview["case"], "to_do")
		done = self.record()
		self.assertEqual((done["money"], done["left_to_give"]), ("To refund", ITEM_RATE))
		self.assertEqual((self.credit_notes(), self.payouts()), ([done["credit_note"]], []))

	def test_a_part_paid_order_owes_less_first(self):
		"""Two pieces, one paid: the first back settles what is owed, the second is the customer's money."""
		invoice = bill(self.order)
		paid = flt(invoice.grand_total) - ITEM_RATE
		test_order_refunds.create_payment_entry(invoice, "Cash", paid, "ZZ-PART")
		frappe.set_user(make_staff_user("Stock User"))
		first = self.record()
		self.assertEqual((first["money"], first["left_to_give"]), ("Settled", 0))
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 0)
		second = self.record()
		self.assertEqual((second["money"], second["left_to_give"]), ("To refund", ITEM_RATE))

	def test_more_back_than_what_is_owed_settles_the_invoice_and_leaves_the_rest(self):
		invoice = bill(self.order)
		paid = flt(invoice.grand_total) - ITEM_RATE
		test_order_refunds.create_payment_entry(invoice, "Cash", paid, "ZZ-PART")
		frappe.set_user(make_staff_user("Stock User"))
		done = self.record(qty=2)
		self.assertEqual((done["credit"], done["left_to_give"]), (2 * ITEM_RATE, 2 * ITEM_RATE - ITEM_RATE))
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 0)

	def test_a_piece_never_invoiced_is_credited_by_nobody(self):
		"""Two sent, one invoiced: the first back is the one not invoiced, the second is credited, once."""
		partly = make_sales_invoice(self.order.name)
		partly.items[0].qty = 1
		partly.insert(ignore_permissions=True)
		partly.submit()
		frappe.set_user(self.admin)
		first = self.record()
		self.assertEqual((first["money"], first["credit_note"], self.credit_notes()), ("Settled", None, []))
		second = self.record()
		self.assertEqual((second["credit"], self.credit_notes()), (ITEM_RATE, [second["credit_note"]]))


class TestAnOrdinarySaleInTheWindow(WindowCase):
	def test_a_sale_of_the_office_is_the_same_with_and_without_the_shop(self):
		self.clerk = make_staff_user("Stock User")
		frappe.get_doc("User", self.clerk).add_roles("Accounts Manager")
		results = []
		for hooks in ([], ["commera.orders.desk_returns.get_shop_return"]):
			with patch.object(self.window.frappe, "get_hooks", self.hooks_with(hooks)):
				results.append(self.return_one_piece())
		self.assertEqual(results[0], results[1])
		self.assertEqual(results[0]["money"], "Refunded")

	def hooks_with(self, answer):
		real = frappe.get_hooks
		return lambda hook=None, *args, **kwargs: (
			answer if hook == "neo_shop_return" else real(hook, *args, **kwargs)
		)

	def return_one_piece(self) -> dict:
		frappe.set_user("Administrator")
		from commera.tests.test_return_credit_notes import bill_parcel

		order = make_test_sales_order("Sales")
		keep_in_stock(order)
		note = ship(order)
		invoice = bill_parcel(note.name)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		pay(invoice)
		frappe.set_user(self.clerk)
		context = self.window.get_return_context(delivery_note=note.name)
		preview = self.window.preview_return(delivery_note=note.name, lines=self.lines(note))
		done = self.record(note, money="refund", mode_of_payment="Cash")
		return {
			"modes": context["modes_of_payment"],
			"online": context["online_refund"],
			"asked": context["asked"],
			"rights": context["permissions"],
			"invoiced": context["lines"][0]["invoiced_net"],
			**{key: preview[key] for key in ("case", "credit", "reduce", "give", "due_after")},
			**{key: done[key] for key in ("money", "credit", "left_to_give", "pieces")},
			"credit_notes": len(self.credit_notes(order)),
			"paid": frappe.db.get_value("Payment Entry", done["payment_entry"], "paid_amount"),
		}
