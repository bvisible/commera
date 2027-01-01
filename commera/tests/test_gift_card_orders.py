# //// Neoffice — added file (no upstream equivalent). A gift card on the shop's orders (commera_loyalty).
"""The card is spent once, when the order is placed, and given back when it is cancelled. Sold without VAT it pays (a
journal books it and the order keeps its full price), any other card is a discount: the till's rule."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry  # //// Neoffice
from frappe import _
from frappe.core.doctype.user_permission.test_user_permission import create_user  # //// Neoffice
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.utils.data import flt, nowdate

from commera import refunds  # //// Neoffice
from commera.api.admin.customers import get_customer, get_customers  # //// Neoffice
from commera.api.admin.fulfilment import fulfil_items, record_payment  # //// Neoffice
from commera.api.admin.orders import cancel_order, get_order, get_orders  # //// Neoffice
from commera.api.admin.payments import save_payment_integration
from commera.api.admin.refunds import get_sales_order_refund_status
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.placement import place_order  # //// Neoffice — moved by upstream
from commera.commera_loyalty import emails, ledger
from commera.order_notice import get_money_to_send  # //// Neoffice
from commera.orders.credit_notes import save_credit_note  # //// Neoffice
from commera.orders.invoicing import get_order_due  # //// Neoffice — moved by upstream
from commera.orders.payments import describe_payment_state, read_paid_orders  # //// Neoffice
from commera.orders.refunds import cancel_shopper_order, close_refunded_order  # //// Neoffice
from commera.orders.shopper_view.order_detail import build_order_detail_view  # //// Neoffice
from commera.platform.compat import make_sales_invoice, make_sales_return  # //// Neoffice
from commera.platform.roles import COMMERA_ADMIN
from commera.tests import test_payment_hooks as hooks
from commera.tests.refund_support import create_refund_payment_entry, credit_pieces
from commera.tests.test_admin_orders import acting_as  # //// Neoffice
from commera.tests.test_gift_cards import GiftCardCartCase, balance_of, make_card
from commera.tests.test_offline_payments import make_staff
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_order_refunds import credit_part_of  # //// Neoffice
from commera.tests.test_swiss_payments import ensure_bank_account

LIABILITY = "ZZ Gift Cards Sold"
GATEWAY = "Wire Transfer"  # a mode of payment ERPNext ships with


class GiftCardOrderCase(GiftCardCartCase):
	def setUp(self):
		super().setUp()
		ensure_bank_account()
		# A gateway's money is booked on the account of its Mode of Payment.
		mode = frappe.get_doc("Mode of Payment", GATEWAY)
		if not any(row.company == hooks.COMPANY for row in mode.accounts):
			account = {"company": hooks.COMPANY, "default_account": hooks.DEFAULT_CASH_ACCOUNT}
			mode.append("accounts", account)
			mode.save(ignore_permissions=True)

	def place(self, card, mode=COD_PAYMENT_MODE, gateway_amount=None):
		"""Placed as the gateway's webhook or the confirmation page does, with no rights of its own."""
		quotation = self.with_card(card)
		frappe.set_user("Guest")
		order = place_order(quotation, mode, gateway_amount, "ZZ-REF" if gateway_amount else None)
		frappe.set_user("Administrator")
		return frappe.get_doc("Sales Order", order.name)

	def cancel(self, order):
		frappe.set_user(make_staff())
		frappe.get_doc("Sales Order", order.name).cancel()
		frappe.set_user("Administrator")

	def total(self) -> float:
		return flt(self.quotation.rounded_total or self.quotation.grand_total)

	def invoice_of(self, order):
		name = frappe.db.get_value(
			"Sales Invoice Item", {"sales_order": order.name, "docstatus": 1}, "parent"
		)
		return name and frappe.get_doc("Sales Invoice", name)


class TestGiftCardAsDiscount(GiftCardOrderCase):
	def test_the_order_takes_the_card_once(self):
		card = make_card(30)
		order = self.place(card)
		self.assertEqual(order.custom_gift_card, card.name)
		self.assertEqual(flt(order.grand_total, 2), flt(self.total() - 30, 2))
		self.assertEqual(balance_of(card), 0)
		self.assertFalse(order.custom_gift_card_journal)

	def test_the_holder_is_written_to_after_the_commit(self):
		card = make_card(30)
		with patch("frappe.enqueue") as enqueue:
			order = self.place(card)
		calls = [c.kwargs for c in enqueue.call_args_list if c.args and c.args[0] == emails.send_balance]
		sent = [(c["order"], c["spent"], c["left"], c["enqueue_after_commit"]) for c in calls]
		self.assertEqual(sent, [(order.name, 30, 0, True)])

	def test_a_card_pays_only_what_the_order_costs(self):
		card = make_card(self.total() + 40)
		order = self.place(card, "Gift Card")
		self.assertEqual(flt(order.grand_total), 0)
		self.assertEqual(balance_of(card), 40)
		self.assertEqual(flt(self.invoice_of(order).outstanding_amount), 0)

	def test_the_gateway_charges_the_rest_and_the_invoice_is_paid(self):
		card = make_card(30)
		order = self.place(card, GATEWAY, self.total() - 30)
		self.assertEqual(flt(self.invoice_of(order).outstanding_amount), 0)

	def test_a_cancelled_order_gives_the_card_back(self):
		card = make_card(100)
		order = self.place(card)
		self.cancel(order)
		self.assertEqual(balance_of(card), 100)

	def test_an_order_closed_once_paid_back_whole_gives_the_card_back(self):
		"""Closed and not cancelled: no hook of a cancel runs."""
		card = make_card(30)
		order = self.place(card)
		with patch("commera.orders.refunds.is_refunded_before_shipping", return_value=True):
			close_refunded_order(order.name)
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "status"), "Closed")
		self.assertEqual(balance_of(card), 30)
		with self.assertRaisesRegex(frappe.ValidationError, "its gift card got its money back"):
			frappe.get_doc("Sales Order", order.name).update_status("Draft")

	def test_an_invoiced_order_whose_credit_note_gave_the_card_back_stays_closed(self):
		card = make_card(30)
		order = self.place(card, GATEWAY, self.total() - 30)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		cancel_order(order.name)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "status"), "Closed")
		self.assertEqual(balance_of(card), 30)

		with self.assertRaisesRegex(frappe.ValidationError, "its gift card got its money back"):
			frappe.get_doc("Sales Order", order.name).update_status("Draft")

	def test_a_duplicate_of_the_order_takes_neither_the_card_nor_its_discount(self):
		card = make_card(100)
		order = self.place(card)
		frappe.set_user(make_staff())
		copy = frappe.copy_doc(order)
		copy.insert()
		frappe.set_user("Administrator")
		self.assertFalse(copy.custom_gift_card)
		self.assertEqual(flt(copy.grand_total, 2), self.total())


class TestGiftCardAsPayment(GiftCardOrderCase):
	@classmethod
	def setUpClass(cls):
		cls.ensure_origin_fields()
		super().setUpClass()

	@staticmethod
	def ensure_origin_fields():
		"""Before the transaction of the tests starts: a column commits."""
		for fieldname, fieldtype, options in (
			("pos_next_origin", "Select", "\nSold with VAT\nSold without VAT\nGiven for free"),
			("pos_next_sale_account", "Link", "Account"),
		):
			if not frappe.get_meta("Coupon Code").has_field(fieldname):
				create_custom_field(
					"Coupon Code",
					{"fieldname": fieldname, "label": fieldname, "fieldtype": fieldtype, "options": options},
				)

	def sold_without_vat(self, amount):
		company = self.quotation.company
		account = frappe.db.get_value("Account", {"company": company, "account_name": LIABILITY})
		if not account:
			parent = frappe.db.get_value(
				"Account", {"company": company, "root_type": "Liability", "is_group": 1}
			)
			account = (
				frappe.get_doc(
					{
						"doctype": "Account",
						"account_name": LIABILITY,
						"parent_account": parent,
						"company": company,
					}
				)
				.insert(ignore_permissions=True)
				.name
			)
		card = make_card(amount)
		values = {"pos_next_origin": "Sold without VAT", "pos_next_sale_account": account}
		frappe.db.set_value("Coupon Code", card.name, values)
		card.account = account
		return card

	def test_the_order_keeps_its_price_and_the_journal_books_the_card(self):
		card = self.sold_without_vat(30)
		order = self.place(card)
		self.assertEqual(flt(order.rounded_total or order.grand_total, 2), self.total())
		self.assertEqual(flt(order.discount_amount), 0)
		journal = frappe.get_doc("Journal Entry", order.custom_gift_card_journal)
		self.assertEqual(journal.docstatus, 1)
		debits = {row.account: flt(row.debit) for row in journal.accounts if flt(row.debit)}
		self.assertEqual(debits, {card.account: 30})
		self.assertEqual(balance_of(card), 0)
		self.assertEqual(flt(get_order_due(order), 2), flt(self.total() - 30, 2))

	def test_the_invoice_of_a_gateway_order_takes_the_card(self):
		card = self.sold_without_vat(30)
		order = self.place(card, GATEWAY, self.total() - 30)
		invoice = self.invoice_of(order)
		self.assertEqual(flt(invoice.outstanding_amount), 0)
		self.assertEqual(flt(invoice.rounded_total or invoice.grand_total, 2), self.total())

	def test_the_team_cancels_an_order_a_card_paid_and_the_card_gets_its_part_back(self):
		for gateway_amount in (None, self.total() - 30):
			with self.subTest(gateway_amount=gateway_amount):
				card = self.sold_without_vat(30 if gateway_amount else self.total())
				order = self.place(card, GATEWAY if gateway_amount else "Gift Card", gateway_amount)
				worth = flt(order.custom_gift_card_amount)
				frappe.set_user(make_staff_user(COMMERA_ADMIN))
				asked = get_sales_order_refund_status(order.name)["cancellation"]
				self.assertEqual(asked["gift_card_refund"], worth)
				self.assertEqual(
					asked["gateway_refund"] + asked["manual_refund"], flt(gateway_amount or 0, 2)
				)
				cancel_order(order.name, expected_version=asked["version"])
				frappe.set_user("Administrator")
				self.assertEqual(balance_of(card), worth)
				self.quotation = self.create_cart_quotation()

	def test_an_order_all_credited_closes_once_its_money_is_back_too(self):
		"""The credit note gives the card its part: the cash alone is left, and the order is over once it is back."""
		rest = flt(self.total() / 2, 2)
		card = self.sold_without_vat(rest)
		order = self.place(card)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		record_payment(order.name, rest)
		self.assertIsNone(get_sales_order_refund_status(order.name)["cancellation"])
		credit_pieces(order, self.total())
		self.assertEqual(balance_of(card), rest)

		create_refund_payment_entry(order.name, amount=rest)

		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "status"), "Closed")
		self.assertEqual(balance_of(card), rest)

	def test_once_the_money_part_is_back_a_cancel_gives_the_card_its_part(self):
		"""No invoice yet, so no credit note: the card still pays for its goods, and the merchant may end the order."""
		save_payment_integration("transfer_before_shipping", 1, {})
		rest = flt(self.total() / 2, 2)
		card = self.sold_without_vat(rest)
		order = self.place(card, "Transfer Before Shipping")
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Order", order.name, party_amount=rest)
			entry.update({"mode_of_payment": GATEWAY, "reference_no": "ZZ-DESK", "reference_date": nowdate()})
			entry.insert()
			entry.submit()
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		create_refund_payment_entry(order.name, amount=rest)
		self.assertNotEqual(frappe.db.get_value("Sales Order", order.name, "status"), "Closed")

		asked = get_sales_order_refund_status(order.name)["cancellation"]
		sent = (asked["gateway_refund"], asked["manual_refund"], asked["gift_card_refund"])
		self.assertEqual((sent, asked["fully_refunded"]), ((0, 0, rest), False))
		cancel_order(order.name, expected_version=asked["version"])
		frappe.set_user("Administrator")
		self.assertEqual(balance_of(card), rest)

	def test_a_shopper_cancels_what_a_card_paid_in_part_while_no_cash_was_taken(self):
		card = self.sold_without_vat(30)
		order = self.place(card)
		shopper = create_user("zz-card-shopper@example.com", "Customer").name
		order.db_set("owner", shopper, update_modified=False)
		frappe.set_user(shopper)
		self.assertTrue(build_order_detail_view(order.name)["can_cancel"])
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")
		self.assertEqual(balance_of(card), 30)

	def test_a_cards_own_journal_is_not_the_customers_money(self):
		"""The part of a card given back that no credit note took sits on the customer: it is the card's."""
		card = self.sold_without_vat(30)
		order = self.place(card, GATEWAY, self.total() - 30)
		self.book_on_the_customer(order, card.account, 10)

		refunds.require_no_loose_money(order)

		self.book_on_the_customer(order, hooks.DEFAULT_CASH_ACCOUNT, 10)
		with self.assertRaisesRegex(frappe.ValidationError, "tied to no order"):
			refunds.require_no_loose_money(order)

	def book_on_the_customer(self, order, against: str, amount: float):
		receivable = frappe.db.get_value("Sales Invoice", self.invoice_of(order).name, "debit_to")
		party = {"account": receivable, "party_type": "Customer", "party": order.customer}
		with acting_as("accountant"):
			journal = frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"voucher_type": "Journal Entry",
					"company": order.company,
					"posting_date": frappe.utils.nowdate(),
					"accounts": [
						{**party, "debit_in_account_currency": amount},
						{"account": against, "credit_in_account_currency": amount},
					],
				}
			)
			journal.insert()
			journal.submit()

	def test_a_card_covering_the_order_leaves_nothing_to_pay(self):
		card = self.sold_without_vat(self.total() + 10)
		order = self.place(card, "Gift Card")
		self.assertEqual(flt(self.invoice_of(order).outstanding_amount), 0)
		self.assertEqual(balance_of(card), 10)

	def test_a_transfer_order_asks_for_the_rest_only(self):
		save_payment_integration("transfer_before_shipping", 1, {})
		card = self.sold_without_vat(30)
		order = self.place(card, "Transfer Before Shipping")
		frappe.set_user("Guest")
		from commera.commera_b2b.offline import hold_for_payment
		from commera.platform.session import system_user_session

		with system_user_session():
			hold_for_payment(frappe.get_doc("Sales Order", order.name))
		frappe.set_user("Administrator")
		asked = frappe.db.get_value(
			"Payment Request", {"reference_name": order.name, "docstatus": 1}, "grand_total"
		)
		self.assertEqual(flt(asked, 2), flt(self.total() - 30, 2))

	# //// Neoffice — an invoiced order keeps its invoice: the card's part goes back against the credit note.
	def cancel_as_its_shopper(self, order):
		shopper = create_user("zz-card-shopper@example.com", "Customer").name
		order.db_set("owner", shopper, update_modified=False)
		frappe.set_user(shopper)
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")

	def said_of(self, order):
		"""What the shop and its buyer read of the payment: the state, and what was given back."""
		order = frappe.get_doc("Sales Order", order.name)
		paid = read_paid_orders([order.name], orders={order.name: order})
		return describe_payment_state(order, paid)["key"], flt(paid[order.name].refunded, 2)

	def read_by_its_shopper(self, order) -> dict:
		frappe.set_user(frappe.db.get_value("Sales Order", order.name, "owner"))
		summary = build_order_detail_view(order.name)["payment_summary"]
		frappe.set_user("Administrator")
		self.assertEqual(
			(summary["state_key"], flt(summary["refunded_amount"], 2)), ("refunded", self.total())
		)
		return summary

	def assert_nothing_left_open(self, order):
		open_amounts = frappe.get_all(
			"Sales Invoice", filters={"customer": order.customer, "docstatus": 1}, pluck="outstanding_amount"
		)
		self.assertEqual([flt(amount, 2) for amount in open_amounts if flt(amount, 2)], [])

	# //// Neoffice — the card's own journal entry is no advance typed by hand: the cancel is not refused for it.
	def test_a_transfer_order_part_paid_by_a_sold_card_is_cancelled_and_the_card_comes_back(self):
		save_payment_integration("transfer_before_shipping", 1, {})
		card = self.sold_without_vat(30)
		order = self.place(card, "Transfer Before Shipping")
		self.assertIsNone(self.invoice_of(order))
		self.assertEqual(balance_of(card), 0)

		self.cancel_as_its_shopper(order)

		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "docstatus"), 2)
		self.assertEqual(balance_of(card), 30)

	def test_a_paid_order_cancelled_gives_the_sold_card_and_the_money_back(self):
		card = self.sold_without_vat(30)
		order = self.place(card, GATEWAY, self.total() - 30)

		self.cancel_as_its_shopper(order)

		self.assertEqual(balance_of(card), 30)
		self.assertEqual(self.said_of(order), ("partially_refunded", 30))
		paid_out = {"party": order.customer, "payment_type": "Pay", "docstatus": 1}
		# //// Neoffice — no provider holds the money part: nobody has sent it back yet, the merchant does.
		self.assertEqual(frappe.get_all("Payment Entry", filters=paid_out, pluck="paid_amount"), [])
		frappe.set_user(make_staff())
		create_refund_payment_entry(order.name)
		frappe.set_user("Administrator")
		refunded = frappe.get_all("Payment Entry", filters=paid_out, pluck="paid_amount")
		self.assertEqual([flt(amount, 2) for amount in refunded], [flt(self.total() - 30, 2)])
		self.assertEqual(self.said_of(order), ("refunded", self.total()))
		self.assertIsNone(self.read_by_its_shopper(order)["refunded_to"], "a part went back on the card")
		self.assert_nothing_left_open(order)

	def test_an_order_a_sold_card_paid_entirely_can_be_cancelled(self):
		card = self.sold_without_vat(self.total() + 10)
		order = self.place(card, "Gift Card")
		self.assertEqual(self.said_of(order), ("paid", 0))

		self.cancel_as_its_shopper(order)

		self.assertEqual(balance_of(card), flt(self.total() + 10, 2))
		self.assertEqual(self.said_of(order), ("refunded", self.total()))
		self.assertEqual(self.read_by_its_shopper(order)["refunded_to"], _("Gift Card"))
		paid = read_paid_orders([order.name])[order.name]
		(refund,) = paid.refunds
		self.assertEqual(refund["name"], ledger.get_ref(card.name), "a till's card has its code in its name")
		# //// Neoffice — told at its own hour in the order's activity, as money given back is.
		given = frappe.get_last_doc(
			"Comment", {"reference_doctype": "Coupon Code", "reference_name": card.name}
		)
		self.assertEqual(refund["at"], given.creation)
		self.assert_nothing_left_open(order)

	def read_customer(self) -> tuple[dict, dict]:
		"""The customer's page and their row in the list, which count the same orders the same way."""
		customer = self.quotation.party_name
		page = get_customer(customer)
		[row] = [row for row in get_customers(search=customer)["customers"] if row["id"] == customer]
		self.assertEqual(
			(row["orders"], row["spent"], row["refunded_orders"]),
			(page["orders"], page["spent"], page["refunded_orders"]),
		)
		repeats = [row["id"] for row in get_customers(search=customer, tab="repeat")["customers"]]
		self.assertEqual(repeats, [customer] if page["paid_orders"] >= 2 else [])
		return page, row

	def test_the_customers_list_says_an_order_its_card_paid_is_paid(self):
		"""The page said « All paid », the list « none paid » and the Repeat tab nothing."""
		# The list does not show them before their first order.
		before = get_customer(self.quotation.party_name)
		for number in (1, 2):
			self.quotation = self.create_cart_quotation()
			order = self.place(self.sold_without_vat(self.total() + 10), "Gift Card")
			page, row = self.read_customer()
			self.assertEqual(
				(page["paid_orders"], row["paid_by_card"]), (before["paid_orders"] + number, number)
			)
		self.assertEqual(page["spent"], before["spent"], "the card's money came in when the card was sold")
		self.assertAlmostEqual(page["average_order"], self.total())
		frappe.set_user(make_staff())
		self.assertEqual(get_order(order.name)["customer_summary"]["paid_by_card"], 2)
		frappe.set_user("Administrator")

	def test_a_card_and_money_paid_ahead_leave_nothing_to_ask_for(self):
		"""Each alone fell short of the total: the order stayed in « Unpaid », said paid."""
		by_card = flt(self.total() * 0.4, 2)
		order = self.place(self.sold_without_vat(by_card))
		order.db_set("custom_ecommerce_payment_mode", GATEWAY)

		def unpaid():
			page = get_orders(status="unpaid", conditions=[["customer", "=", order.customer]])
			return [row["name"] for row in page["orders"]]

		self.assertEqual(unpaid(), [order.name])
		with acting_as("accountant"):
			rest = flt(self.total() - by_card, 2)
			entry = get_payment_entry(
				"Sales Order", order.name, party_amount=rest, bank_account=hooks.DEFAULT_CASH_ACCOUNT
			)
			entry.update({"reference_no": "ZZ-AHEAD", "reference_date": order.transaction_date})
			entry.insert()
			entry.submit()
		self.assertEqual(unpaid(), [])

	def test_what_a_card_paid_in_part_and_what_came_back_of_it_count_once(self):
		by_card = flt(self.total() * 0.4, 2)
		order = self.place(self.sold_without_vat(by_card))
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()
			invoice.submit()
		page, row = self.read_customer()
		self.assertEqual((page["paid_orders"], page["partly_paid_orders"], row["paid_by_card"]), (1, 1, 1))
		self.assertAlmostEqual(page["bought_this_year"], self.total())

		for kept, paid in ((self.total() / 2, 1), (0, 0)):
			with acting_as("accountant"):
				save_credit_note(invoice.name, {row.so_detail: 1 for row in invoice.items})
			page, row = self.read_customer()
			self.assertEqual((page["paid_orders"], row["paid_by_card"]), (paid, paid))
			self.assertEqual(page["refunded_orders"], 1 - paid)
			self.assertAlmostEqual(page["bought_this_year"], kept, 2)

	# //// Neoffice — goods a gift card paid for still leave when only the money part was given back.
	def mixed_order(self):
		"""Four fifths paid by a card sold without VAT, the rest by the gateway: invoiced and paid at once."""
		by_card = flt(self.total() * 0.8, 2)
		money = flt(self.total() - by_card, 2)
		order = self.place(self.sold_without_vat(by_card), GATEWAY, money)
		return order, money

	def test_the_rest_ships_once_only_the_money_part_is_given_back(self):
		order, money = self.mixed_order()
		with acting_as("accountant"):
			credit_part_of(order, money)
		frappe.set_user(make_staff())
		create_refund_payment_entry(order.name, amount=money)

		self.assertTrue(fulfil_items(order.name)["delivery_note"])
		frappe.set_user("Administrator")

	def test_an_order_all_taken_back_is_not_shipped_whatever_paid_it(self):
		order, money = self.mixed_order()
		with acting_as("accountant"):
			note = make_sales_return(self.invoice_of(order).name)
			note.insert()
			note.submit()
			entry = get_payment_entry("Sales Invoice", note.name)
			entry.paid_amount = entry.received_amount = money
			entry.references[0].allocated_amount = -money
			entry.reference_no = f"ZZ-DESK-{frappe.generate_hash(length=8)}"
			entry.reference_date = frappe.utils.nowdate()
			entry.insert()
			entry.submit()
		frappe.set_user(make_staff())

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(order.name)
		frappe.set_user("Administrator")

	def test_an_order_a_card_paid_alone_ends_with_its_credit_note(self):
		"""No money moved, so no refund ever closes it: its goods stay in the shop, and the merchant may end the order."""
		card = self.sold_without_vat(self.total())
		order = self.place(card, "Gift Card")
		with acting_as("accountant"):
			invoice = self.invoice_of(order) or make_sales_invoice(order.name)
			if invoice.docstatus == 0:
				invoice.insert()
				invoice.submit()
			note = make_sales_return(invoice.name)
			note.insert()
			note.submit()
		self.assertEqual(balance_of(card), self.total())

		frappe.set_user(make_staff())
		frappe.db.savepoint("before_the_goods_leave")
		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(order.name)
		frappe.db.rollback(save_point="before_the_goods_leave")  # as the refused request does
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		asked = get_sales_order_refund_status(order.name)["cancellation"]
		sent = (asked["gateway_refund"], asked["manual_refund"], asked["gift_card_refund"])
		self.assertEqual(sent, (0, 0, 0))
		cancel_order(order.name, expected_version=asked["version"])
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "status"), "Closed")
		self.assertEqual(balance_of(card), self.total(), "the card is credited once")

	def test_no_cancel_is_offered_when_the_credit_notes_cannot_take_the_rest(self):
		"""A price given back on every unit leaves no quantity to credit: the cancel would be refused on the click."""
		order, money = self.mixed_order()
		with acting_as("accountant"):
			credit_part_of(order, money)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		create_refund_payment_entry(order.name, amount=money)
		self.assertIsNone(get_sales_order_refund_status(order.name)["cancellation"])
		frappe.set_user("Administrator")

		self.quotation = self.create_cart_quotation()
		order = self.place(self.sold_without_vat(self.total()), "Gift Card")
		with acting_as("accountant"):
			credit_part_of(order, 20)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		self.assertIsNone(get_sales_order_refund_status(order.name)["cancellation"], "no money ever moved")
		frappe.set_user("Administrator")

	def test_the_cash_of_an_order_is_seen_once_its_card_has_its_part_back(self):
		"""The shop still holds the cash: its buyer asks for it, the cancel is not theirs."""
		rest = flt(self.total() / 2, 2)
		order = self.place(self.sold_without_vat(rest))
		shopper = create_user("zz-card-shopper@example.com", "Customer").name
		order.db_set("owner", shopper, update_modified=False)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		record_payment(order.name, rest)
		credit_pieces(order, self.total())
		frappe.set_user(shopper)
		self.assertFalse(build_order_detail_view(order.name)["can_cancel"])
		frappe.set_user("Administrator")

	def test_the_email_of_a_cancel_names_the_money_alone(self):
		"""The card's part goes back to the card: it is no money on its way."""
		order, money = self.mixed_order()
		self.assertEqual(get_money_to_send(order.name), money)

	def test_cancelling_the_order_cancels_the_journal_and_gives_the_card_back(self):
		card = self.sold_without_vat(30)
		order = self.place(card)
		self.cancel(order)
		self.assertEqual(frappe.db.get_value("Journal Entry", order.custom_gift_card_journal, "docstatus"), 2)
		self.assertEqual(balance_of(card), 30)
