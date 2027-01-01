# //// Neoffice — added file (no upstream equivalent)
"""An order nobody paid whose goods came back, and a bill credited to be written again: what the shop and the buyer read."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin.customers import get_customer_spending
from commera.api.admin.orders import get_order
from commera.orders.credit_notes import save_credit_note
from commera.orders.invoicing import get_order_due
from commera.orders.payments import read_paid_orders
from commera.orders.shopper_view import labels
from commera.orders.shopper_view import order_detail as orders_view
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.compat import make_delivery_note, make_sales_invoice, make_sales_return
from commera.platform.roles import COMMERA_ADMIN
from commera.refunds import settle
from commera.sdk import orders as sdk_orders
from commera.shop_themes import neo_orders_view
from commera.shop_themes.neo_orders_view import is_payable
from commera.shop_themes.pickup_view import PICKUP, READY
from commera.tests import test_return_credit_notes as credit_notes
from commera.tests.test_account_papers import join_portal
from commera.tests.test_admin_orders import ITEM_RATE, acting_as
from commera.tests.test_order_access import make_staff_user, make_website_user
from commera.tests.test_return_credit_notes import COD_CHARGE, SHIPPING, invoice, owed_on, ship


def make_order():
	return left_unpaid_online(credit_notes.make_order())


def left_unpaid_online(order):
	"""An order nobody chose a payment for is paid at the door: these ones were to be paid by card, and were not."""
	order.db_set("custom_ecommerce_payment_mode", "Stripe")
	return order


class TestUnpaidReturns(IntegrationTestCase):
	# The module is imported, not its class: that one would be played here a second time.
	bring_back = credit_notes.TestWhatComesBackIsTakenOffTheInvoice.bring_back

	def sell(self, paid=0.0):
		order, bill, delivery_note = credit_notes.TestWhatComesBackIsTakenOffTheInvoice.sell(self, paid)
		return left_unpaid_online(order), bill, delivery_note

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shop_admin = make_staff_user(COMMERA_ADMIN)

	def read_payment(self, order) -> tuple:
		"""What the shop reads on the order: its payment, and what is left to pay."""
		frappe.set_user(self.shop_admin)
		try:
			detail = get_order(order.name)
		finally:
			frappe.set_user("Administrator")
		return detail["payment_state"]["key"], detail["amount_due"]

	def test_an_unpaid_order_whose_goods_all_came_back_awaits_no_money(self):
		"""It read « Payment pending » for ever, with 0 to pay."""
		order, _bill, delivery_note = self.sell()
		self.bring_back(delivery_note)
		self.assertEqual(self.read_payment(order), ("pending", ITEM_RATE))

		self.bring_back(delivery_note)

		self.assertEqual(self.read_payment(order), ("not_charged", 0))
		order.reload()
		paid_orders = read_paid_orders([order.name], orders={order.name: order})
		spending = get_customer_spending(order.customer, [order], paid_orders)
		self.assertEqual(
			(spending["paid_orders"], spending["refunded_orders"], spending["payment_pending_orders"]),
			(0, 0, 0),
		)
		[told] = sdk_orders.get_orders([order.name]).values()
		self.assertEqual((told["payment_state"], told["is_paid"]), ("not_charged", False))

	def test_the_centimes_two_rounded_credit_notes_leave_are_awaited_from_nobody(self):
		order, bill, delivery_note = self.sell()
		self.bring_back(delivery_note, 2)
		for left, expected in ((0.05, "not_charged"), (0.5, "pending")):
			bill.db_set("outstanding_amount", left)
			self.assertEqual(self.read_payment(order)[0], expected, left)

	def test_an_order_billed_in_part_is_paid_on_its_invoice(self):
		"""The order asked for the whole and the invoice for its part: both paid, the buyer paid twice."""
		order = make_order()
		self.assertTrue(is_payable(order, "pending", 0))
		bill = make_sales_invoice(order.name)
		bill.items[0].qty = 1
		with acting_as("accountant"):
			bill.insert()
			bill.submit()
		self.assertFalse(is_payable(order.reload(), "pending", 0))

	def test_the_buyer_reads_that_nothing_was_charged(self):
		order, _bill, delivery_note = self.sell()
		order.db_set("owner", make_website_user())
		join_portal(order.customer, order.owner)
		self.bring_back(delivery_note, 2)

		frappe.set_user(order.owner)
		view = build_order_detail_view(order.name)

		self.assertTrue(view["payment_summary"]["is_not_charged"])
		self.assertIsNone(view["documents"]["pay_url"])
		steps = [(step["key"], step["state"]) for step in view["stepper"]]
		self.assertEqual(steps, [("delivered", "done"), ("returned", "done")], "no money is to go back")

	def test_the_buyer_is_asked_for_what_was_kept(self):
		"""One unit of two back: the shop read what the other one costs, and the buyer « Pay on delivery » for both."""
		for mode, paid, asked_under in (
			("COD", 0, "cod_due_amount"),
			(PICKUP, 0, "due_in_store"),
			("Stripe", ITEM_RATE / 4, "left_to_pay"),
		):
			with self.subTest(mode):
				order, bill, delivery_note = self.sell(paid=paid)
				order.db_set({"owner": make_website_user(), "custom_ecommerce_payment_mode": mode})
				join_portal(order.customer, order.owner)
				self.bring_back(delivery_note)
				self.assertEqual(self.read_payment(order)[1], ITEM_RATE - paid)

				frappe.set_user(order.owner)
				told = build_order_detail_view(order.name)["payment_summary"]
				frappe.set_user("Administrator")
				self.assertEqual(told[asked_under], owed_on(bill))
				self.assertEqual(told["left_to_pay"], ITEM_RATE - paid)

	def test_the_list_asks_at_the_counter_for_what_was_kept(self):
		"""The other unit still waits at the shop: the list asked the whole again, and the page half of it."""
		order, _bill, delivery_note = self.sell()
		self.bring_back(delivery_note)
		row = {"name": order.name, "currency": order.currency, "grand_total": order.grand_total}
		row["stage"] = {"pickup": True}
		line = neo_orders_view.say_next_step(row, {"key": READY}, {}, "at_pickup", 0.0, 0)
		self.assertIn(labels.format_money_plain(ITEM_RATE, order.currency), line)

	def test_a_rest_under_a_cent_is_nothing(self):
		order, _bill, _delivery_note = self.sell()
		order.db_set({"owner": make_website_user(), "custom_ecommerce_payment_mode": PICKUP})
		join_portal(order.customer, order.owner)
		frappe.set_user(order.owner)
		almost_all = {order.name: 2 * ITEM_RATE - 1e-9}
		with patch.object(neo_orders_view, "read_credited_off", return_value=almost_all):
			told = build_order_detail_view(order.name)["payment_summary"]
		self.assertEqual((told["left_to_pay"], told["due_in_store"]), (0.0, 0.0))

	def test_the_shipping_kept_on_the_invoice_is_still_awaited(self):
		"""Paid at the door: the parcel came back unpaid, its shipping is still due."""
		order = credit_notes.make_order(shipping_and_cod=True)
		invoice(order)
		self.bring_back(ship(order), 2)
		self.assertEqual(self.read_payment(order), ("cod", SHIPPING + COD_CHARGE))

	def test_an_invoice_credited_by_hand_awaits_its_money_while_the_buyer_has_the_goods(self):
		order, bill, delivery_note = self.sell()
		note = make_sales_return(bill.name)
		note.update_billed_amount_in_sales_order = 1
		with acting_as("accountant"):
			note.insert()
			note.submit()
		settle(bill.name, note.name)
		self.assertEqual(self.read_payment(order)[0], "pending")

		# Written again: the new invoice asks for the whole, then for the unit kept when the other one is back.
		again = make_sales_invoice(order.name)
		with acting_as("accountant"):
			again.insert()
			again.submit()
		self.assertEqual(self.read_payment(order), ("pending", 2 * ITEM_RATE))
		self.bring_back(delivery_note)
		self.assertEqual(owed_on(again), ITEM_RATE)
		self.assertEqual(self.read_payment(order), ("pending", ITEM_RATE))
		self.assertEqual(get_order_due(order), ITEM_RATE)

	def test_a_credit_note_nobody_matched_yet_is_counted_once(self):
		"""ERPNext leaves a note written by hand open beside its invoice. The bill written again, one unit back: the shop
		asked for two units, and took the money of both."""
		order, bill, delivery_note = self.sell()
		with acting_as("accountant"):
			note = make_sales_return(bill.name)
			note.update_billed_amount_in_sales_order = 1
			note.update_outstanding_for_self = 1
			note.insert()
			note.submit()
			again = make_sales_invoice(order.name)
			again.insert()
			again.submit()
		self.assertEqual(
			(owed_on(bill), owed_on(note)), (2 * ITEM_RATE, -2 * ITEM_RATE), "nothing matched them"
		)
		self.assertEqual(self.read_payment(order), ("pending", 2 * ITEM_RATE))
		self.bring_back(delivery_note)

		self.assertEqual(sum(map(owed_on, (bill, note, again))), ITEM_RATE)
		self.assertEqual(self.read_payment(order), ("pending", ITEM_RATE))
		self.assertEqual(get_order_due(order), ITEM_RATE)

		settle(bill.name, note.name)
		self.assertEqual(self.read_payment(order), ("pending", ITEM_RATE), "matched, it says the same")

	def test_one_unit_billed_again_carries_no_shipping(self):
		"""Counted by its share of the goods, the second bill brought half the shipping with it."""
		order = left_unpaid_online(credit_notes.make_order(shipping_and_cod=True))
		bill, delivery_note = invoice(order), ship(order)
		with acting_as("accountant"):
			note = make_sales_return(bill.name)
			note.items[0].qty = -1
			note.update_billed_amount_in_sales_order = 1
			note.insert()
			note.submit()
		settle(bill.name, note.name)
		with acting_as("accountant"):
			again = make_sales_invoice(order.name)
			again.update({"shipping_rule": None, "taxes_and_charges": None, "taxes": []})
			again.items[0].qty = 1
			again.insert()
			again.submit()
		self.assertEqual((owed_on(note), owed_on(again)), (0, ITEM_RATE))
		self.bring_back(delivery_note)

		asked = sum(map(owed_on, (bill, note, again)))
		self.assertEqual(asked, ITEM_RATE + SHIPPING, "the note gave the charge of the door back")
		self.assertEqual(get_order_due(order), asked)

	def test_what_was_never_sent_is_still_awaited(self):
		"""One unit of two sent and back, the bill credited whole: the other one is still to send, and to pay."""
		order = make_order()
		bill = invoice(order)
		parcel = make_delivery_note(order.name)
		parcel.items[0].qty = 1
		parcel.insert()
		parcel.submit()
		self.bring_back(parcel)
		with acting_as("accountant"):
			save_credit_note(bill.name, {bill.items[0].so_detail: 1})
		self.assertEqual(owed_on(bill), 0)

		self.assertEqual(self.read_payment(order)[0], "pending")

	def test_the_goods_the_buyer_still_holds_are_awaited_whatever_was_credited(self):
		"""One unit back, the bill credited whole by hand to be written again: nobody has written it yet."""
		order, bill, delivery_note = self.sell()
		with acting_as("accountant"):
			note = make_sales_return(bill.name)
			note.insert()
			note.submit()
		settle(bill.name, note.name)
		self.assertEqual(owed_on(bill), 0)
		self.bring_back(delivery_note)

		self.assertEqual(self.read_payment(order)[0], "pending")

	def test_a_bill_settled_by_the_books_was_not_left_unpaid(self):
		"""The bank's money, booked by journal: no Payment Entry says it, and « Not charged » would deny it."""
		order, bill, delivery_note = self.sell()
		cash = frappe.db.get_value("Company", bill.company, "default_cash_account")
		with acting_as("accountant"):
			journal = frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"voucher_type": "Bank Entry",
					"company": bill.company,
					"posting_date": bill.posting_date,
					"cheque_no": "ZZ-BANK",
					"cheque_date": bill.posting_date,
					"accounts": [
						{"account": cash, "debit_in_account_currency": owed_on(bill)},
						{
							"account": bill.debit_to,
							"party_type": "Customer",
							"party": bill.customer,
							"reference_type": "Sales Invoice",
							"reference_name": bill.name,
							"credit_in_account_currency": owed_on(bill),
						},
					],
				}
			)
			journal.insert()
			journal.submit()
		self.assertEqual(owed_on(bill), 0)
		self.bring_back(delivery_note, 2)

		self.assertNotEqual(self.read_payment(order)[0], "not_charged")

	def test_a_paid_order_whose_goods_all_came_back_keeps_its_word(self):
		order, _bill, delivery_note = self.sell(paid=2 * ITEM_RATE)
		self.bring_back(delivery_note, 2)
		self.assertEqual(self.read_payment(order), ("paid", 0))
