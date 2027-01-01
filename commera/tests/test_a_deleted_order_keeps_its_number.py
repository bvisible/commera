# //// Neoffice — added file (no upstream equivalent)
"""A deleted order of the shop keeps its number: what the shop still holds under it is never read for the next order. An
order of the desk gives its number back, as ERPNext does. The merchant cancels and deletes every order here."""

import json
from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.core.doctype.deleted_document.deleted_document import restore
from frappe.model.naming import revert_series_if_last
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b import offline
from commera.events import order_events, outbox
from commera.orders.payments import describe_payment
from commera.orders.return_requests import read_pending_rows, read_requests
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_account_papers import bill, pay, ship
from commera.tests.test_admin_customers import ensure_payment_mode
from commera.tests.test_admin_orders import acting_as, make_test_sales_order
from commera.tests.test_gift_card_orders import GiftCardOrderCase
from commera.tests.test_gift_cards import GiftCardCartCase, balance_of, make_card
from commera.tests.test_return_requests import ReturnCase
from commera.tests.test_swiss_payments import ensure_bank_account


def put_the_counter_back(order):
	"""As a counter put back in the ERP's naming settings: the next order is given the number of `order`, which is deleted."""
	revert_series_if_last(order.naming_series, order.name, order)


class NumberCase:
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		# What the shop commits by itself would outlive the test.
		self.enterContext(testing.without_commits())

	def make_order(self, order_type="Shopping Cart", mode=offline.TRANSFER, **options):
		with acting_as("client_admin"):
			order = make_test_sales_order(order_type=order_type, **options)
		order.db_set("custom_ecommerce_payment_mode", mode)
		return order

	def cancel(self, *papers):
		with acting_as("client_admin"):
			for paper in papers:
				frappe.get_doc(paper.doctype, paper.name).cancel()

	def delete(self, *papers):
		with acting_as("client_admin"):
			for paper in papers:
				frappe.delete_doc(paper.doctype, paper.name)

	def amend(self, order):
		"""The desk's Amend: a copy that names the cancelled one, saved then submitted."""
		# The copy is validated: the payment mode it names is a link that must exist on a clean site.
		ensure_payment_mode(order.custom_ecommerce_payment_mode)
		with acting_as("client_admin"):
			again = frappe.copy_doc(frappe.get_doc("Sales Order", order.name))
			again.update({"amended_from": order.name, "docstatus": 0})
			again.insert()
			again.submit()
		return again

	def cancel_and_delete(self, *papers):
		"""The order comes last: the ERP keeps it while another paper names it."""
		self.cancel(*papers)
		self.delete(*papers)


class TestTheNumberOfADeletedOrder(NumberCase, IntegrationTestCase):
	def test_no_other_order_of_the_shop_is_given_it(self):
		first = self.make_order()
		self.cancel_and_delete(first)
		draft = self.make_order(submit=False)
		self.delete(draft)

		names = [first.name, draft.name, self.make_order().name, self.make_order("Sales").name]

		self.assertEqual(len(set(names)), 4)
		self.assertEqual(names, sorted(names))

	def test_an_order_of_the_desk_gives_it_back(self):
		first = self.make_order("Sales")
		self.cancel_and_delete(first)

		self.assertEqual(self.make_order("Sales").name, first.name)

	def test_a_deletion_the_erp_refuses_leaves_the_order_whole(self):
		order = self.make_order()
		with acting_as("warehouse"):
			parcel = ship(order)
		self.cancel(parcel, order)
		with self.assertRaises(frappe.LinkExistsError):
			self.delete(order)
		series = frappe.db.get_value("Sales Order", order.name, "naming_series")
		self.assertEqual(series, order.naming_series)

		self.delete(parcel, order)

		self.assertNotEqual(self.make_order().name, order.name)

	def test_nor_is_the_number_of_an_amended_one(self):
		"""Cancelled, amended, that one deleted, and the first amended again: Frappe wrote the same « -1 » twice."""
		first = self.make_order()
		self.cancel(first)
		names = []
		for _time in range(3):
			again = self.amend(first)
			names.append(again.name)
			self.cancel_and_delete(again)

		self.assertEqual(names, [f"{first.name}-{n}" for n in (1, 2, 3)])

	def test_an_order_amended_already_is_not_amended_twice(self):
		first = self.make_order()
		self.cancel(first)
		self.cancel_and_delete(self.amend(first))
		self.amend(first)

		with self.assertRaises(frappe.DuplicateEntryError):
			self.amend(first)

	def test_the_bin_keeps_the_whole_order(self):
		# Restoring checks each link of the order: a mode of payment that every site has.
		order = self.make_order(submit=False, mode=COD_PAYMENT_MODE)
		self.delete(order)
		filters = {"deleted_doctype": "Sales Order", "deleted_name": order.name}
		name, data = frappe.db.get_value("Deleted Document", filters, ["name", "data"])
		self.assertEqual(json.loads(data)["naming_series"], order.naming_series)

		restore(name)

		back = frappe.db.get_value("Deleted Document", name, "new_name")
		self.assertNotEqual(back, order.name)
		self.assertEqual(frappe.db.get_value("Sales Order", back, "customer"), order.customer)


class TestItsGiftCard(NumberCase, GiftCardCartCase):
	place = GiftCardOrderCase.place

	def setUp(self):
		super().setUp()
		# The old shop's letters after a sale: the ERP wants each one deleted before its order.
		if frappe.db.exists("DocType", "Purchase Follow-up"):
			frappe.db.set_value("Purchase Follow-up", {"enabled": 1}, "enabled", 0)

	def order_again(self, card):
		with acting_as("client_admin"):
			self.quotation = self.create_cart_quotation()
		return self.place(card)

	def test_the_card_of_the_next_order_is_debited(self):
		card = make_card(30)
		first = self.place(card)
		self.assertEqual(balance_of(card), 0)
		self.cancel_and_delete(first)
		self.assertEqual(balance_of(card), 30)

		again = self.order_again(card)

		self.assertEqual(again.custom_gift_card, card.name)
		self.assertEqual(balance_of(card), 0)

	def test_and_given_back_when_that_order_is_cancelled(self):
		card = make_card(30)
		self.cancel_and_delete(self.place(card))
		again = self.order_again(card)
		self.assertEqual(balance_of(card), 0)

		self.cancel(again)

		self.assertEqual(balance_of(card), 30)

	def test_the_card_of_an_order_amended_again_is_debited(self):
		"""The amended one was cancelled then deleted, and the first is amended a second time."""
		card = make_card(30)
		first = self.place(card)
		self.cancel(first)
		amended = self.amend(first)
		self.assertEqual((amended.name, balance_of(card)), (f"{first.name}-1", 0))
		self.cancel_and_delete(amended)
		self.assertEqual(balance_of(card), 30)

		again = self.amend(first)

		self.assertEqual((again.custom_gift_card, flt(again.custom_gift_card_amount)), (card.name, 30))
		self.assertEqual(balance_of(card), 0)
		self.cancel(again)
		self.assertEqual(balance_of(card), 30)


class TestItsRefund(NumberCase, IntegrationTestCase):
	def setUp(self):
		super().setUp()
		ensure_bank_account()

	def pay_order(self, order):
		"""A transfer whose text is the number of the order: the accountant books it against that order."""
		entry = get_payment_entry("Sales Order", order.name)
		entry.update({"reference_no": order.name, "reference_date": nowdate()})
		with acting_as("accountant"):
			entry.insert()
			entry.submit()

	def test_the_next_order_of_the_customer_does_not_read_as_refunded(self):
		first = self.make_order()
		self.pay_order(first)
		self.cancel(first)
		with acting_as("client_admin"):
			create_refund_payment_entry(first.name)
		self.delete(first)

		again = self.make_order()
		again.db_set("customer", first.customer)
		again = frappe.get_doc("Sales Order", again.name)
		self.pay_order(again)

		self.assertEqual(describe_payment(again)["key"], "paid")


class TestItsReturnRequest(NumberCase, ReturnCase):
	def test_the_next_buyer_is_not_given_it(self):
		self.ask(qty=1)
		frappe.set_user("Administrator")
		self.assertEqual(len(read_requests([self.order.name])), 1)
		self.cancel_and_delete(self.note, self.order)

		again = self.make_order()
		again.db_set("owner", self.other)
		self.deliver(again)

		self.assertEqual(read_requests([again.name]), [])
		self.assertEqual(read_pending_rows(again.name), [])
		frappe.set_user(self.other)
		self.assertTrue(build_order_detail_view(again.name)["can_return"])


class TestItsEvents(NumberCase, IntegrationTestCase):
	def test_the_next_order_paid_on_delivery_is_told_as_paid(self):
		# A trial site holds the events of the orders it deleted before.
		frappe.db.delete("Commera Event", {"reference_doctype": "Sales Order"})
		first = self.make_order(mode=COD_PAYMENT_MODE)
		outbox.fire_event("order_paid", "Sales Order", first.name)
		self.cancel_and_delete(first)

		again = self.make_order(mode=COD_PAYMENT_MODE)
		# The hourly pass makes up for a payment the shop was not told of.
		with (
			patch("commera.commera_payment_gateways.payment_entry.on_payment_entry_submit"),
			acting_as("accountant"),
		):
			pay(bill(again))
		with patch.object(order_events, "fire_event") as fired:
			order_events.sweep_missed_cod_payments()

		self.assertIn(("order_paid", "Sales Order", again.name), [call.args for call in fired.call_args_list])
