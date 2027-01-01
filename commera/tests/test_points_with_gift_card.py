# //// Neoffice — added file (no upstream equivalent). Points and a gift card on one order, and what a return gives.
"""The points are taken off first, the card then pays all or part of what is left. What comes back, comes back each on
its side: the points to the balance, the card's part to the card, the rest in money."""

import math
from importlib.util import find_spec
from itertools import product
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe import _
from frappe.utils.data import add_days, flt, today

from commera import refunds
from commera.api.admin.customers import get_customer
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.gateways import get_checkout_payment_methods
from commera.checkout.placement import place_order
from commera.commera_loyalty import buyer, earning, points, points_orders, returns
from commera.discounts.codes import add_code
from commera.orders.credit_notes import save_credit_note
from commera.orders.desk_returns import ShopReturn
from commera.orders.invoicing import get_order_due
from commera.orders.neo_delivery_note import get_credit_notes_written
from commera.orders.neo_payments import read_credited_whole
from commera.orders.print_views import get_invoice_view
from commera.orders.store_returns import DESK_WINDOW
from commera.platform.compat import make_sales_invoice, make_sales_return
from commera.platform.roles import COMMERA_ADMIN
from commera.shop_themes.papers_view import get_invoice_state
from commera.tests import application_order, shop_discounts
from commera.tests import test_gift_card_orders as cards
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_account_papers import ship
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_gift_cards import balance_of, make_card
from commera.tests.test_loyalty_points import FACTOR, GATEWAY, PROGRAM, PointsOrderCase, give_points
from commera.tests.test_loyalty_points import balance_of as points_of
from commera.tests.test_offline_payments import make_staff
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_order_refunds import credit_part_of
from commera.tests.test_return_requests import keep_in_stock

SOLD = "sold without VAT"  # it pays as money, by a journal; any other card is a discount
MOVED = "neo_points_moved_from"  # neoffice_theme: the points used that others made up for
AT_SALE = "neo_points_at_sale"  # neoffice_theme: what a sale gave, before its returns


class TogetherCase(PointsOrderCase):
	"""Two articles at the same price: a half is one of them."""

	book_a_sold_card = cards.TestGiftCardAsPayment.sold_without_vat
	cancel_as_its_shopper = cards.TestGiftCardAsPayment.cancel_as_its_shopper
	said_of = cards.TestGiftCardAsPayment.said_of

	@classmethod
	def setUpClass(cls):
		cards.TestGiftCardAsPayment.ensure_origin_fields()
		super().setUpClass()

	def card(self, amount, kind=None):
		return self.book_a_sold_card(amount) if kind == SOLD else make_card(amount)

	def basket(self, used=0, card=None, qty=2, delivery=0, vat=0, included=1, **values):
		if frappe.db.get_value("Quotation", self.quotation.name, "docstatus"):  # ordered: another basket
			self.quotation = self.create_cart_quotation()
		frappe.set_user(make_staff())
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.items[0].qty = qty
		quotation.save()
		self.price = flt(quotation.rounded_total or quotation.grand_total)
		tax = {
			"account_head": frappe.db.get_value("Loyalty Program", PROGRAM, "expense_account"),
			"description": "ZZ",
		}
		if delivery:
			quotation.append("taxes", {**tax, "charge_type": "Actual", "tax_amount": delivery})
		if vat:
			rate = {"charge_type": "On Net Total", "rate": vat, "included_in_print_rate": included}
			quotation.append("taxes", {**tax, **rate})
		quotation.update({**values, "custom_loyalty_points": used, "custom_gift_card": card and card.name})
		quotation.save()
		return quotation

	def order(self, used=0, card=None, qty=2, mode=GATEWAY, **values):
		"""Paid as the gateway's webhook does: what the points and the card leave."""
		quotation = self.basket(used, card, qty, **values)
		left = flt(quotation.rounded_total or quotation.grand_total)
		reference = None
		if mode == GATEWAY and left <= 0:
			mode = "Gift Card" if card else "Loyalty Points"
		elif mode == GATEWAY:
			reference = f"ZZ-{frappe.generate_hash(length=8)}"
		frappe.set_user("Guest")
		order = place_order(quotation, mode, left if reference else None, reference)
		frappe.set_user("Administrator")
		return frappe.get_doc("Sales Order", order.name)

	def invoice_of(self, order):
		"""The invoice of an order, never one of its credit notes."""
		filters = {"sales_order": order.name, "docstatus": 1}
		names = frappe.get_all("Sales Invoice Item", filters=filters, pluck="parent")
		name = frappe.db.get_value("Sales Invoice", {"name": ["in", names or [""]], "is_return": 0})
		return name and frappe.get_doc("Sales Invoice", name)

	def take_back(self, order, qty=1):
		"""The goods come back: the credit note the shop writes for them, read again."""
		invoice = self.invoice_of(order)
		note = save_credit_note(invoice.name, {row.so_detail: qty for row in invoice.items})
		return frappe.get_doc("Sales Invoice", note.name)

	def take_back_with_delivery(self, order, qty=1):
		"""The same in the ERP's returns window, « give the delivery back too » ticked."""
		invoice = self.invoice_of(order)
		fee = {"parent": invoice.name, "charge_type": "Actual"}
		frappe.db.set_value("Sales Taxes and Charges", fee, "commera_cart_charge", "delivery")
		note = make_sales_return(invoice.name)
		note.items[0].qty = -qty
		shop = ShopReturn(frappe._dict(name=None), order)  # nothing was shipped here
		shop.count_credit_note(note, delivery=True)
		shop.write_credit_note(note)
		return frappe.get_doc("Sales Invoice", note.name)

	def bill_in_two(self, order, discount=None) -> list:
		"""One article on each invoice."""
		paid = []
		for _part in range(2):
			with acting_as("accountant"):
				invoice = make_sales_invoice(order.name)
				invoice.items[0].qty = 1
				if discount:
					invoice.discount_amount = discount
				invoice.insert()
				invoice.submit()
			paid.append(frappe.get_doc("Sales Invoice", invoice.name))
		return paid

	def code_worth(self, percentage: float) -> str:
		discount = shop_discounts.create(
			{
				"title": f"ZZ {frappe.generate_hash(length=6)}",
				"discount_type": "Amount Off Order",
				"applies_to": "All Products",
				"value_type": "Percentage",
				"value": percentage,
			}
		)
		return add_code(discount, f"zz{frappe.generate_hash(length=8)}")

	def used_on(self, order) -> int:
		"""The points this order still uses, as ERPNext's entries say."""
		filters = {"invoice": self.invoice_of(order).name, "redeem_against": ["is", "set"]}
		return -sum(frappe.get_all("Loyalty Point Entry", filters=filters, pluck="loyalty_points"))

	def owed_to_customer(self) -> float:
		"""What the books owe the buyer over all his invoices: below zero, it is his to pay."""
		filters = {"customer": self.customer, "docstatus": 1}
		return flt(-sum(frappe.get_all("Sales Invoice", filters=filters, pluck="outstanding_amount")), 2)

	def on_the_customer(self) -> float:
		"""The same, from the ledger: nothing may sit on his account beside the invoices."""
		filters = {"party_type": "Customer", "party": self.customer, "is_cancelled": 0}
		rows = frappe.get_all("GL Entry", filters=filters, fields=["debit", "credit"])
		return flt(sum(flt(row.credit) - flt(row.debit) for row in rows), 2)

	def cancel_the_note(self, note):
		with acting_as("head_accountant"):
			frappe.get_doc("Sales Invoice", note.name).cancel()

	def assert_owed(self, amount: float):
		self.assertEqual((self.owed_to_customer(), self.on_the_customer()), (flt(amount, 2),) * 2)


class TestTogetherOnTheCart(TogetherCase):
	def test_the_points_come_off_first_and_the_card_pays_part_of_the_rest(self):
		quotation = self.basket(200, self.card(30))
		self.assertEqual(flt(quotation.rounded_total or quotation.grand_total, 2), flt(self.price - 40, 2))
		self.assertEqual((quotation.custom_loyalty_points, flt(quotation.custom_loyalty_amount)), (200, 10))
		self.assertEqual(flt(quotation.custom_gift_card_amount), 30)

	def test_a_card_worth_more_pays_what_the_points_leave_and_no_more(self):
		quotation = self.basket(200, self.card(5000))
		self.assertEqual(flt(quotation.rounded_total or quotation.grand_total, 2), 0)
		self.assertEqual((quotation.custom_loyalty_points, flt(quotation.custom_loyalty_amount)), (200, 10))
		self.assertEqual(flt(quotation.custom_gift_card_amount, 2), flt(self.price - 10, 2))
		frappe.set_user("Guest")
		self.assertEqual(get_checkout_payment_methods(quotation), ["Gift Card"])

	def test_points_that_pay_it_all_leave_the_card_as_it_is(self):
		give_points(self.customer, 100000)
		quotation = self.basket(100000, self.card(30))
		self.assertEqual(flt(quotation.rounded_total or quotation.grand_total, 2), 0)
		self.assertEqual(flt(quotation.custom_gift_card_amount), 0)
		self.assertEqual(flt(quotation.custom_loyalty_amount, 2), flt(self.price, 2))
		frappe.set_user("Guest")
		self.assertEqual(get_checkout_payment_methods(quotation), ["Loyalty Points"])

	def test_the_two_come_off_to_the_cent_after_a_discount_before_tax(self):
		quotation = self.basket(200, self.card(30), apply_discount_on="Net Total", discount_amount=15)
		self.assertEqual(flt(quotation.grand_total, 2), flt(self.price - 15 - 10 - 30, 2))
		self.assertEqual(flt(quotation.custom_gift_card_amount, 2), 30)

	def test_the_card_pays_the_delivery_too(self):
		quotation = self.basket(200, self.card(5000), delivery=12)
		self.assertEqual(flt(quotation.rounded_total or quotation.grand_total, 2), 0)
		self.assertEqual(flt(quotation.custom_gift_card_amount, 2), flt(self.price + 12 - 10, 2))

	def test_a_card_code_leaves_the_points_on_the_cart(self):
		cart = self.shopping_cart(self.shopper())
		points.set_cart_points(cart, 200)
		card = make_card(30)
		cart.add_discount_code(card.code)
		self.assertEqual((cart.custom_loyalty_points, cart.custom_gift_card), (200, card.name))
		priced = cart.get_priced_cart()
		amounts = {row["kind"]: flt(row["amount"], 2) for row in priced["discounts"] if row.get("kind")}
		self.assertEqual(amounts, {"points": 10, "gift_card": 30})

	def test_points_leave_the_card_on_the_cart(self):
		cart = self.shopping_cart(self.shopper())
		card = make_card(30)
		cart.add_discount_code(card.code)
		points.set_cart_points(cart, 200)
		self.assertEqual((cart.custom_loyalty_points, cart.custom_gift_card), (200, card.name))

	def test_the_lines_of_the_cart_say_the_points_then_the_card(self):
		cart = self.shopping_cart(self.shopper())
		cart.add_discount_code(make_card(30).code)
		points.set_cart_points(cart, 200)
		kinds = [row.get("kind") for row in cart.get_priced_cart()["discounts"]]
		self.assertEqual(kinds, ["points", "gift_card"])

	def test_a_discount_code_still_takes_the_place_of_the_points_and_the_reverse(self):
		code = self.code_worth(10)
		cart = self.shopping_cart(self.shopper())
		points.set_cart_points(cart, 200)
		cart.add_discount_code(code)
		self.assertFalse(cart.custom_loyalty_points)
		self.assertTrue(cart.discount_codes)
		points.set_cart_points(cart, 200)
		self.assertEqual((cart.custom_loyalty_points, cart.discount_codes), (200, None))


class TestTogetherOnTheOrder(TogetherCase):
	def assert_both_paid(self, kind):
		card = self.card(50, kind)
		order = self.order(200, card)
		invoice = self.invoice_of(order)
		self.assertEqual((invoice.loyalty_points, flt(invoice.loyalty_amount)), (200, 10))
		self.assertEqual(self.used_on(order), 200)
		self.assertEqual(balance_of(card), 0)
		self.assert_owed(0)

	def test_points_and_a_discount_card_and_money_pay_the_invoice(self):
		self.assert_both_paid(None)

	def test_points_and_a_sold_card_and_money_pay_the_invoice(self):
		self.assert_both_paid(SOLD)

	def assert_nothing_left_to_pay(self, kind):
		card = self.card(1000, kind)
		order = self.order(200, card)
		self.assertEqual((order.custom_loyalty_points, flt(order.custom_loyalty_amount)), (200, 10))
		self.assertEqual(balance_of(card), flt(1000 - (self.price - 10), 2))
		invoice = self.invoice_of(order)
		self.assertEqual((invoice.loyalty_points, flt(invoice.outstanding_amount, 2)), (200, 0))
		self.assert_owed(0)

	def test_points_and_a_discount_card_pay_the_whole_order(self):
		self.assert_nothing_left_to_pay(None)

	def test_points_and_a_sold_card_pay_the_whole_order(self):
		self.assert_nothing_left_to_pay(SOLD)

	def assert_all_back_before_the_invoice(self, kind):
		card = self.card(50, kind)
		order = self.order(200, card, mode=COD_PAYMENT_MODE)
		self.assertEqual((points_of(self.customer), balance_of(card)), (300, 0))
		frappe.set_user(make_staff())
		frappe.get_doc("Sales Order", order.name).cancel()
		frappe.set_user("Administrator")
		self.assertEqual((points_of(self.customer), balance_of(card)), (500, 50))
		self.assert_owed(0)

	def test_an_order_cancelled_before_its_invoice_gives_both_back(self):
		self.assert_all_back_before_the_invoice(None)

	def test_an_order_cancelled_before_its_invoice_gives_a_sold_card_and_the_points_back(self):
		self.assert_all_back_before_the_invoice(SOLD)

	def test_a_basket_left_there_takes_neither(self):
		card = self.card(50)
		self.basket(200, card)
		self.assertEqual((points_of(self.customer), balance_of(card)), (500, 50))

	def assert_all_back_after_the_invoice(self, kind):
		card = self.card(50, kind)
		order = self.order(200, card)
		self.cancel_as_its_shopper(order)
		self.assertEqual((points_of(self.customer), balance_of(card)), (500, 50))
		self.assert_owed(self.price - 60)

	def test_an_invoiced_order_cancelled_gives_the_points_the_card_and_the_money(self):
		self.assert_all_back_after_the_invoice(None)

	def test_an_invoiced_order_cancelled_gives_the_points_the_sold_card_and_the_money(self):
		self.assert_all_back_after_the_invoice(SOLD)

	def test_an_order_paid_whole_by_both_and_cancelled_owes_no_money(self):
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				card = self.card(1000, kind)
				order = self.order(200, card)
				self.cancel_as_its_shopper(order)
				self.assertEqual((points_of(self.customer), balance_of(card)), (500, 1000))
				self.assert_owed(0)

	def test_an_order_invoiced_in_two_times_uses_the_whole_card(self):
		"""The points go on the first invoice, the sold card on both: nothing of it is left aside."""
		self.basket()
		card = self.card(self.price - 20, SOLD)
		paid = self.bill_in_two(self.order(200, card, mode=COD_PAYMENT_MODE))
		self.assertEqual([invoice.loyalty_points for invoice in paid], [200, 0])
		self.assertEqual(flt(sum(flt(invoice.total_advance) for invoice in paid), 2), flt(self.price - 20, 2))
		self.assert_owed(-10)

	def test_a_discount_nobody_types_leaves_the_card_what_each_invoice_asks(self):
		"""It is off the invoice while the points and the card are counted, and back on it when it is saved."""
		values = {"discount_type": "Amount Off Order", "applies_to": "All Products", "method": "Automatic"}
		rule = shop_discounts.create({"title": "ZZ ten", "value_type": "Percentage", "value": 10, **values})
		self.addCleanup(shop_discounts.switch_off, rule)
		self.basket()  # its price holds the discount
		order = self.order(200, self.card(self.price - 20, SOLD), mode=COD_PAYMENT_MODE)
		self.assertTrue(flt(order.discount_amount))
		paid = self.bill_in_two(order, discount=flt(order.discount_amount) / 2)
		self.assertEqual([invoice.loyalty_points for invoice in paid], [200, 0])
		self.assertEqual([flt(invoice.outstanding_amount, 2) for invoice in paid], [0, 10])
		self.assert_owed(-10)

	def test_a_draft_invoice_that_bills_less_takes_less_of_the_card(self):
		self.basket()
		order = self.order(200, self.card(self.price - 20, SOLD), mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			draft = make_sales_invoice(order.name).insert()
			self.assertEqual(flt(draft.total_advance, 2), flt(self.price - 20, 2))
			draft = frappe.get_doc("Sales Invoice", draft.name)
			draft.items[0].qty = 1
			draft.save()
			self.assertEqual((draft.loyalty_points, flt(draft.loyalty_amount)), (200, 10))
			self.assertEqual(flt(draft.total_advance, 2), flt(self.price / 2 - 10, 2))
			draft.items[0].qty = 2
			draft.save()
		self.assertEqual(flt(draft.total_advance, 2), flt(self.price - 20, 2))


class TestAReturn(TogetherCase):
	"""One of the two articles comes back: half of each thing that paid them."""

	def assert_half_back(self, used, card=None):
		"""Returns the order and its credit note. The money is what the points and the card did not pay."""
		by_points, by_card = flt(used * FACTOR, 2), balance_of(card) if card else 0
		order = self.order(used, card)
		note = self.take_back(order)
		self.assertEqual(self.used_on(order), used / 2)
		if card:
			self.assertEqual(balance_of(card), flt(by_card / 2, 2))
		self.assert_owed((self.price - by_points - by_card) / 2)
		return order, note

	def assert_the_rest_back(self, order, used, card=None, amount=0):
		self.cancel_as_its_shopper(order)
		self.assertEqual(points_of(self.customer), 500)
		if card:
			self.assertEqual(balance_of(card), amount)
		self.assert_owed(self.price - used * FACTOR - amount)

	def test_half_the_points_come_back_then_the_rest(self):
		order, _note = self.assert_half_back(200)
		self.assert_the_rest_back(order, 200)

	def test_only_the_points_of_an_order_are_the_shops_to_give_back(self):
		"""neoffice_theme gives back those of any other sale: the returns window would announce them twice."""
		note = self.take_back(self.order(200))
		self.assertTrue(returns.gives_the_points_back(note))
		self.assertEqual([row["said"] for row in returns.tell_the_window(note)], ["100 points"])
		frappe.db.set_value("Sales Invoice Item", {"parent": note.return_against}, "sales_order", None)
		self.assertFalse(returns.gives_the_points_back(note))
		self.assertEqual(returns.tell_the_window(note), [])

	def test_the_points_come_back_with_our_hooks_first(self):
		self.assert_back_after_a_cancelled_note("commera")

	def test_the_points_come_back_with_the_hooks_of_neoffice_theme_first(self):
		self.assert_back_after_a_cancelled_note("neoffice_theme")

	def assert_back_after_a_cancelled_note(self, app):
		"""After the shop, the theme put back the points a last credit note had just given back."""
		with application_order.runs_first(app):
			order, note = self.assert_half_back(200)
			self.cancel_the_note(note)
			self.assertEqual(self.used_on(order), 200)
			self.assert_the_rest_back(order, 200)

	def test_half_a_discount_card_comes_back_then_the_rest(self):
		card = self.card(50)
		order, _note = self.assert_half_back(0, card)
		self.assert_the_rest_back(order, 0, card, 50)

	def test_half_a_sold_card_comes_back_then_the_rest(self):
		card = self.card(50, SOLD)
		order, _note = self.assert_half_back(0, card)
		self.assertEqual(self.said_of(order), ("partially_refunded", 25))
		self.assert_the_rest_back(order, 0, card, 50)

	def test_half_of_both_come_back_then_the_rest(self):
		card = self.card(50)
		order, _note = self.assert_half_back(200, card)
		self.assert_the_rest_back(order, 200, card, 50)

	def test_half_of_the_points_and_of_a_sold_card_come_back_then_the_rest(self):
		card = self.card(50, SOLD)
		order, _note = self.assert_half_back(200, card)
		self.assert_the_rest_back(order, 200, card, 50)

	def test_a_code_beside_the_card_loses_nothing_of_it(self):
		card = self.card(50)
		order = self.order(0, card, custom_discount_codes=self.code_worth(10))
		self.take_back(order)
		half = flt(self.price * 0.9 / 2, 2)
		self.assertEqual(flt(balance_of(card) + self.owed_to_customer(), 2), half)
		self.take_back(order)
		self.assertEqual(balance_of(card), 50)
		self.assert_owed(half * 2 - 50)

	def test_the_last_return_gives_what_rounding_kept(self):
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				card = self.card(33.35, kind)
				quotation = self.basket(130, card, qty=3)
				money = flt(quotation.rounded_total or quotation.grand_total)
				before = self.owed_to_customer()
				order = self.order(130, card, qty=3)
				for _part in range(3):
					self.take_back(order)
				self.assertEqual((points_of(self.customer), balance_of(card)), (500, 33.35))
				self.assert_owed(before + money)

	def assert_said(self, order, words, key):
		"""What the printed invoice and the buyer's list of invoices say of it."""
		invoice = self.invoice_of(order)
		self.assertEqual(get_invoice_view(invoice)["doc"]["payment_status"], words)
		undone = bool(read_credited_whole([invoice]))
		self.assertEqual(get_invoice_state(invoice, undone, False, False)["key"], key)

	def test_an_invoice_nobody_gave_money_for_is_credited_once_it_all_came_back(self):
		paid = _("Paid in full", context="State of an order")
		credited = _("Credited in full", context="Invoice")
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				self.basket()
				order = self.order(200, self.card(self.price - 10, kind))
				self.assert_said(order, paid, "paid")
				self.take_back(order)
				self.assert_said(order, paid, "paid")
				self.take_back(order)
				self.assert_said(order, credited, "credited")

	def test_an_invoice_paid_in_money_too_stays_paid(self):
		order = self.order(200, self.card(50, SOLD))
		for _part in range(2):
			self.take_back(order)
		self.assert_said(order, _("Paid in full", context="State of an order"), "paid")

	def test_an_invoice_nobody_paid_the_rest_of_is_credited_when_it_came_back_in_parts(self):
		order = self.order(200, self.card(50, SOLD), mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()
			invoice.submit()
		for _part in range(2):
			self.take_back(order)
		self.assert_said(order, _("Credited in full", context="Invoice"), "credited")

	def test_a_return_of_an_order_both_paid_whole_owes_no_money(self):
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				self.basket()
				card = self.card(self.price - 10, kind)
				order = self.order(200, card)
				self.take_back(order)
				self.assertEqual(self.used_on(order), 100)
				self.assertEqual(balance_of(card), flt((self.price - 10) / 2, 2))
				self.assert_owed(0)
				self.take_back(order)
				self.assertEqual((points_of(self.customer), balance_of(card)), (500, flt(self.price - 10, 2)))
				self.assert_owed(0)

	def test_an_order_no_money_paid_is_shipped_until_it_all_came_back(self):
		"""Points, a discount card, a sold card: no payment says that what they paid went back to them."""
		self.basket()
		give_points(self.customer, math.ceil(self.price / FACTOR))
		whole = math.ceil(self.price / FACTOR)
		cases = [(whole, None, 0), (200, None, 0), (200, SOLD, 0), (0, None, 0), (0, SOLD, 0), (0, None, 12)]
		for used, kind, delivery in cases:
			with self.subTest(used=used, kind=kind, delivery=delivery):
				self.basket()
				card = None if used == whole else self.card(self.price + delivery, kind)
				order = self.order(used, card, delivery=delivery)
				for came_back in (False, True):
					self.take_back(order)
					self.assertEqual(refunds.nothing_is_paid_any_more(order.name), came_back)

	def test_what_is_not_billed_yet_still_leaves_once_the_first_part_came_back(self):
		"""The first invoice takes the whole card: credited, the card has it all back, and the rest is paid on delivery."""
		self.basket()
		order = self.order(0, self.card(self.price / 2, SOLD), mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.items[0].qty = 1
			invoice.insert()
			invoice.submit()
		self.take_back(order)
		self.assertFalse(refunds.nothing_is_paid_any_more(order.name))

	def test_all_the_money_back_never_leaves_a_discount_card_spent_for_nothing(self):
		"""A price given back is all the money there was. Refunded by the shop, the order ends and the card comes back; paid
		by the accountant, it stays open: the card still pays for the goods."""
		for by_the_shop in (True, False):
			with self.subTest(by_the_shop=by_the_shop):
				self.basket()
				card = self.card(self.price - 20)
				order = self.order(0, card)
				with acting_as("accountant"):
					note = make_sales_return(self.invoice_of(order).name)
					note.discount_amount = 0
					note.items[0].rate = note.items[0].price_list_rate = 10
					note.insert()
					note.submit()
					if not by_the_shop:
						entry = get_payment_entry("Sales Invoice", note.name)
						entry.update({"reference_no": "ZZ-DESK", "reference_date": today()})
						entry.insert()
						entry.submit()
				if by_the_shop:
					frappe.set_user(make_staff_user(COMMERA_ADMIN))
					create_refund_payment_entry(order.name, amount=20)
					frappe.set_user("Administrator")
				closed = frappe.db.get_value("Sales Order", order.name, "status") == "Closed"
				self.assertEqual(
					(closed, balance_of(card)), (by_the_shop, self.price - 20 if by_the_shop else 0)
				)
				if not closed:
					self.assertFalse(refunds.nothing_is_paid_any_more(order.name))

	def test_goods_all_given_back_in_money_do_not_leave_for_the_card_they_had(self):
		"""The buyer has no card any more: the accountant gives the whole price in money, and the card keeps nothing to pay."""
		self.basket()
		order = self.order(0, self.card(30))
		with acting_as("accountant"):
			note = make_sales_return(self.invoice_of(order).name)
			note.discount_amount = 0
			note.insert()
			note.submit()
			entry = get_payment_entry("Sales Invoice", note.name)
			entry.update({"reference_no": "ZZ-DESK", "reference_date": today()})
			entry.insert()
			entry.submit()
		self.assertTrue(refunds.nothing_is_paid_any_more(order.name))
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "status"), "Closed")

	def test_a_price_given_back_is_money_and_touches_neither(self):
		"""The merchant lowers a price: he gives money, no article came back."""
		card = self.card(50, SOLD)
		order = self.order(200, card)
		with acting_as("accountant"):
			credit_part_of(order, 20)
		self.assertEqual((self.used_on(order), balance_of(card)), (200, 0))
		self.assert_owed(20)

	def test_a_return_before_the_rest_is_paid_leaves_the_half_that_is_due(self):
		card = self.card(50, SOLD)
		order = self.order(200, card, mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()
			invoice.submit()
		self.assert_owed(-(self.price - 60))
		whole = get_customer(order.customer)["bought_this_year"]
		self.assertEqual(whole, order.rounded_total or order.grand_total)
		self.take_back(order)
		self.assertEqual((self.used_on(order), balance_of(card)), (100, 25))
		self.assert_owed(-(self.price - 60) / 2)
		self.assertEqual(get_order_due(order), (self.price - 60) / 2)
		self.assertEqual(get_customer(order.customer)["bought_this_year"], whole / 2, "the card's part, once")
		self.take_back(order)
		self.assertEqual(get_order_due(order), 0)
		self.assertEqual(get_customer(order.customer)["bought_this_year"], 0)

	def test_what_is_bought_goes_down_by_what_the_buyer_owed(self):
		"""Points alone, then one bill for two orders, one of them paid in part by a card."""
		order = self.order(200, mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()
			invoice.submit()
		for left in (1, 0.5, 0):
			bought = get_customer(order.customer)["bought_this_year"]
			self.assertAlmostEqual(bought, (self.price - 10) * left, 2)
			if left:
				self.take_back(order)

		first = self.order(card=self.card(50, SOLD), mode=COD_PAYMENT_MODE)
		second = self.order(mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(second.name, target_doc=make_sales_invoice(first.name))
			invoice.insert()
			invoice.submit()
			save_credit_note(
				invoice.name, {row.so_detail: 1 for row in invoice.items if row.sales_order == first.name}
			)
		self.assertAlmostEqual(get_customer(first.customer)["bought_this_year"], self.price * 1.5, 2)

	def test_a_credit_note_cancelled_takes_again_what_it_gave(self):
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				card = self.card(50, kind)
				before = self.owed_to_customer()
				order = self.order(200, card)
				note = self.take_back(order)
				self.cancel_the_note(note)
				self.assertEqual((self.used_on(order), balance_of(card)), (200, 0))
				self.assert_owed(before)
				self.take_back(order)  # and the next one gives it again
				self.assertEqual((self.used_on(order), balance_of(card)), (100, 25))
				self.cancel_as_its_shopper(order)

	def test_a_journal_cancelled_by_hand_leaves_the_credit_note_in_money(self):
		card = self.card(50, SOLD)
		order = self.order(200, card)
		note = self.take_back(order)
		with acting_as("accountant"):
			frappe.get_doc("Journal Entry", {"custom_commera_credit_note": note.name}).cancel()
		self.assertEqual((self.used_on(order), balance_of(card)), (200, 0))
		self.assert_owed(self.price / 2)

	def test_a_credit_note_whose_card_was_spent_since_is_not_cancelled(self):
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				card = self.card(50, kind)
				note = self.take_back(self.order(0, card))
				frappe.db.set_value("Coupon Code", card.name, "gift_card_amount", 5)
				with self.assertRaisesRegex(frappe.ValidationError, "gift card"):
					self.cancel_the_note(note)

	def test_a_credit_note_whose_points_were_spent_since_is_not_cancelled(self):
		order = self.order(500)
		note = self.take_back(order)
		give_points(self.customer, -points_of(self.customer))
		with self.assertRaisesRegex(frappe.ValidationError, "points"):
			self.cancel_the_note(note)

	def test_a_credit_note_whose_points_another_order_holds_is_not_cancelled(self):
		note = self.take_back(self.order(500))
		# Not invoiced: ERPNext does not count its points as used.
		self.order(points_of(self.customer), mode=COD_PAYMENT_MODE)
		self.assertEqual(points_of(self.customer), 0)
		with self.assertRaisesRegex(frappe.ValidationError, "points"):
			self.cancel_the_note(note)

	def test_a_credit_note_is_cancelled_after_the_points_expired(self):
		"""The balance is below zero by what another order holds, not by what the credit note gave."""
		mine = {"customer": self.customer, "loyalty_points": [">", 0]}
		frappe.db.set_value("Loyalty Point Entry", mine, "expiry_date", today())
		order = self.order(200, self.card(50, SOLD))
		note = self.take_back(order)
		self.order(250, mode=COD_PAYMENT_MODE)
		with patch.object(points_orders, "today", return_value=add_days(today(), 1)):
			self.cancel_the_note(note)
		self.assertEqual(self.used_on(order), 200)

	def test_an_amended_credit_note_gives_back_once(self):
		card = self.card(50, SOLD)
		order = self.order(200, card)
		note = self.take_back(order)
		self.cancel_the_note(note)
		with acting_as("accountant"):
			amended = frappe.copy_doc(
				frappe.get_doc("Sales Invoice", note.name)
			)  # the points it gave come along
			amended.update({"amended_from": note.name, "docstatus": 0})
			amended.insert()
			amended.submit()
		self.assertEqual((self.used_on(order), balance_of(card)), (100, 25))
		self.assert_owed((self.price - 60) / 2)

	def test_each_of_two_invoices_gives_back_what_it_took(self):
		self.basket()
		amount = flt(self.price - 20, 2)
		card = self.card(amount, SOLD)
		notes = []
		for invoice in self.bill_in_two(self.order(200, card, mode=COD_PAYMENT_MODE)):
			notes.append(save_credit_note(invoice.name, {row.so_detail: 1 for row in invoice.items}))
		given = [frappe.db.get_value("Sales Invoice", note.name, "loyalty_points") for note in notes]
		self.assertEqual((given, points_of(self.customer)), ([-200, 0], 500))
		self.assertEqual(balance_of(card), amount)
		self.assert_owed(0)

	def test_each_of_two_invoices_gives_back_what_its_own_discount_was_of_the_card(self):
		card = self.card(50)
		paid = self.bill_in_two(self.order(0, card, mode=COD_PAYMENT_MODE), discount=25)
		for invoice, balance in zip(paid, (25, 50), strict=True):
			save_credit_note(invoice.name, {row.so_detail: 1 for row in invoice.items})
			self.assertEqual(balance_of(card), balance)
		self.assert_owed(0)

	def bill_together(self, orders: list, discount=None, first_qty=2):
		with acting_as("accountant"):
			invoice = make_sales_invoice(orders[1].name, make_sales_invoice(orders[0].name))
			invoice.items[0].qty = first_qty
			invoice.insert()
			if discount:
				invoice = frappe.get_doc("Sales Invoice", invoice.name)
				invoice.discount_amount = discount
				invoice.save()
			invoice.submit()
		return invoice

	def bring_back(self, invoice, *orders):
		names = [order.name for order in orders]
		save_credit_note(
			invoice.name, {row.so_detail: row.qty for row in invoice.items if row.sales_order in names}
		)

	def test_a_discount_typed_over_two_cards_goes_back_with_the_goods_of_each(self):
		"""ERPNext then forgets which order it came from: 70 off for two cards of 80."""
		for first, once, twice in ((0, [35, 0], [50, 20]), (1, [5, 30], [40, 30])):
			with self.subTest(first=first):
				held = [self.card(50), self.card(30)]
				orders = [self.order(0, card, mode=COD_PAYMENT_MODE) for card in held]
				invoice = self.bill_together(orders, discount=70)
				self.bring_back(invoice, orders[first])
				self.assertEqual([balance_of(card) for card in held], once)
				self.bring_back(invoice, orders[1 - first])
				self.assertEqual([balance_of(card) for card in held], twice)

	def test_an_article_added_at_the_desk_gives_the_card_what_its_credit_note_keeps(self):
		card = self.card(50)
		order = self.order(0, card, mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			line = invoice.items[0]
			added = {
				"item_code": line.item_code,
				"qty": 1,
				"uom": line.uom,
				"rate": 100,
				"price_list_rate": 100,
			}
			invoice.append(
				"items", {**added, "income_account": line.income_account, "cost_center": line.cost_center}
			)
			invoice.insert()
			invoice.submit()
			note = make_sales_return(invoice.name)
			note.items = [row for row in note.items if not row.sales_order]
			note.insert()
			note.submit()
		self.assertGreater(balance_of(card), 0)
		self.assertEqual(balance_of(card), -flt(note.discount_amount, 2))

	def test_a_merchants_own_discount_on_the_invoice_is_not_the_cards(self):
		"""50 of the card and 20 more at the desk: half of the goods give back half of the card."""
		card = self.card(50)
		order = self.order(0, card, mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.discount_amount = 70
			invoice.insert()
			invoice.submit()
		save_credit_note(invoice.name, {row.so_detail: 1 for row in invoice.items})
		self.assertEqual(balance_of(card), 25)

	def test_the_last_article_takes_the_whole_discount_a_typed_return_left(self):
		"""A part of it stayed off for the points, which the first return had given back: more came back than was paid."""
		order = self.order(200, qty=3, mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.discount_amount = flt(self.price / 3, 2)
			invoice.insert()
			invoice.submit()
			back = 0
			for qty, typed in ((2, 0), (1, None)):
				note = make_sales_return(invoice.name)
				note.items[0].qty = -qty
				if typed is not None:
					note.discount_amount = typed
				note.insert()
				note.submit()
				back -= flt(note.grand_total)
		self.assertEqual(flt(back, 2), flt(invoice.grand_total, 2))

	def test_a_card_comes_back_when_the_other_order_had_a_code(self):
		for vat in (0, 8.1):
			for first in (0, 1):
				with self.subTest(vat=vat, first=first):
					card = self.card(30)
					code = self.code_worth(10)
					orders = [
						self.order(mode=COD_PAYMENT_MODE, custom_discount_codes=code, vat=vat),
						self.order(0, card, mode=COD_PAYMENT_MODE, vat=vat),
					]
					invoice = self.bill_together(orders)
					self.bring_back(invoice, orders[first])
					self.assertEqual(balance_of(card), 30 if first else 0)
					self.bring_back(invoice, orders[1 - first])
					self.assertEqual(balance_of(card), 30)

	def test_an_order_billed_in_part_beside_another_gives_back_that_part(self):
		held = [self.card(50), self.card(30)]
		orders = [self.order(0, card, mode=COD_PAYMENT_MODE) for card in held]
		invoice = self.bill_together(orders, discount=50, first_qty=1)
		self.bring_back(invoice, *orders)
		self.assertEqual([balance_of(card) for card in held], [25, 25])

	def test_the_discount_of_an_order_without_a_card_goes_to_no_card(self):
		"""30 off by hand and a card of 50, typed again as 70: the second one lost 10."""
		for first, once in ((0, 5), (1, 35)):
			with self.subTest(first=first):
				card = self.card(50)
				orders = [
					self.order(mode=COD_PAYMENT_MODE, discount_amount=30, apply_discount_on="Grand Total"),
					self.order(0, card, mode=COD_PAYMENT_MODE),
				]
				self.assertEqual([order.discount_amount for order in orders], [30, 50])
				invoice = self.bill_together(orders, discount=70)
				self.bring_back(invoice, orders[first])
				self.assertEqual(balance_of(card), once)
				self.bring_back(invoice, orders[1 - first])
				self.assertEqual(balance_of(card), 40)

	def test_a_return_made_with_erpnext_leaves_the_next_one_what_is_left(self):
		"""ERPNext takes the whole card off the first article that comes back."""
		card = self.card(50)
		order = self.order(0, card, custom_discount_codes=self.code_worth(10))
		with acting_as("accountant"):
			note = make_sales_return(self.invoice_of(order).name)
			note.items[0].qty = -1
			note.insert()
			note.submit()
		self.take_back(order)
		self.assertEqual(balance_of(card), 50)
		self.assert_owed(self.price * 0.9 - 50)

	def test_two_orders_on_one_invoice_give_each_its_own_card(self):
		for vat in (0, 8.1):
			for at_once in (False, True):
				with self.subTest(vat=vat, at_once=at_once):
					held = [self.card(50), self.card(30)]
					orders = [self.order(0, card, mode=COD_PAYMENT_MODE, vat=vat) for card in held]
					invoice = self.bill_together(orders)
					if at_once:
						self.bring_back(invoice, *orders)
					else:
						self.bring_back(invoice, orders[0])
						self.assertEqual([balance_of(card) for card in held], [50, 0])
						self.bring_back(invoice, orders[1])
					self.assertEqual([balance_of(card) for card in held], [50, 30])

	def test_the_goods_come_back_when_both_paid_the_delivery_too(self):
		"""The delivery is not given back: the card, which pays last, keeps it. 12 francs of a sold card earn one point,
		where neoffice_theme counts the points of a sale again at its return: ERPNext still takes the used ones off it."""
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				card = self.card(1000, kind)
				order = self.order(200, card, delivery=12)
				self.take_back(order)
				self.assertEqual(
					(self.used_on(order), balance_of(card)), (100, self.left_after(card, order, 0.5))
				)
				self.take_back(order)
				kept = 501 if kind == SOLD and "neoffice_theme" in frappe.get_installed_apps() else 500
				self.assertEqual((points_of(self.customer), balance_of(card)), (kept, 988))
				self.assert_owed(0)

	def test_the_delivery_given_back_goes_where_it_was_paid_from(self):
		"""With one article of two, half of the card is less than what comes back: the rest was owed in money that nobody
		paid."""
		for kind in (None, SOLD):
			with self.subTest(kind=kind):
				card = self.card(1000, kind)
				order = self.order(200, card, delivery=12)
				self.take_back_with_delivery(order)
				self.assert_owed(0)
				self.take_back(order)
				self.assertEqual((points_of(self.customer), balance_of(card)), (500, 1000))
				self.assert_owed(0)

	def test_the_delivery_given_back_never_makes_more_money_than_was_paid(self):
		"""A card above the price of the goods paid a part of the delivery too: half of it leaves too much money."""
		self.basket()  # says the price of the goods
		for kind, amount, used, delivery_first in product(
			(None, SOLD), (60, self.price + 2), (0, 200), (True, False)
		):
			with self.subTest(kind=kind, amount=amount, points=used, delivery_first=delivery_first):
				card = self.card(amount, kind)
				order = self.order(used, card, delivery=12)
				money, before = self.price + 12 - amount - used * FACTOR, self.owed_to_customer()
				backs = [self.take_back_with_delivery, self.take_back]
				for back in backs if delivery_first else reversed(backs):
					back(order)
					self.assertLessEqual(flt(self.owed_to_customer() - before, 2), flt(money, 2))
				self.assertEqual(flt(self.owed_to_customer() - before, 2), flt(money, 2))
				self.assertEqual((points_of(self.customer), balance_of(card)), (500, amount))

	def test_nor_after_a_code_that_took_its_part_off_the_net_total(self):
		"""The card pays the delivery too, which a discount of the net total does not lower; with a VAT added to the
		prices, one franc of that discount takes more than one off the total."""
		for amount, vat, delivery_first in product((60, 1000), (0, 8.1), (True, False, None)):
			with self.subTest(amount=amount, vat=vat, delivery_first=delivery_first):
				card, code = self.card(amount), self.code_worth(10)
				order = self.order(0, card, delivery=12, vat=vat, included=0, custom_discount_codes=code)
				self.assertEqual(self.invoice_of(order).apply_discount_on, "Net Total")
				money = flt(order.rounded_total or order.grand_total)  # what the buyer was asked
				before = self.owed_to_customer()
				cents = 0.02 if vat else 0  # each credit note is rounded
				if delivery_first is None:
					self.take_back_with_delivery(order, 2)
				else:
					backs = [self.take_back_with_delivery, self.take_back]
					for back in backs if delivery_first else reversed(backs):
						back(order)
						self.assertLessEqual(flt(self.owed_to_customer() - before, 2), flt(money + cents, 2))
				self.assertAlmostEqual(self.owed_to_customer() - before, money, delta=cents + 0.001)
				self.assertAlmostEqual(balance_of(card), amount, delta=cents + 0.001)

	def test_the_erps_own_return_with_its_delivery_leaves_no_money_to_owe(self):
		"""ERPNext copies the delivery and the whole discount on the credit note of one article. The card paid it all."""
		card = self.card(1000)
		order = self.order(0, card, delivery=12)
		left, invoice = 1000 - order.custom_gift_card_amount, self.invoice_of(order)
		for goods, delivery in ((self.price / 2, 12), (self.price / 2, 0)):
			note = make_sales_return(invoice.name)
			note.items[0].qty = -1
			if not delivery:
				note.taxes = [tax for tax in note.taxes if tax.charge_type != "Actual"]
			note.insert(ignore_permissions=True)
			note.submit()
			left += goods + delivery
			self.assertEqual(balance_of(card), flt(left, 2))
			self.assert_owed(0)

	def test_a_delivery_put_back_on_a_saved_draft_is_the_cards_too(self):
		"""The draft kept the share of its goods alone: the delivery was owed in money that nobody had paid."""
		card = self.card(1000)
		order = self.order(0, card, delivery=12)
		left = 1000 - order.custom_gift_card_amount
		note = make_sales_return(self.invoice_of(order).name)
		note.items[0].qty = -1
		delivery = [tax for tax in note.taxes if tax.charge_type == "Actual"]
		note.taxes = [tax for tax in note.taxes if tax not in delivery]
		note.insert(ignore_permissions=True)
		for tax in delivery:
			note.append("taxes", tax)
		note.save(ignore_permissions=True)
		note.submit()
		self.assertEqual(balance_of(card), flt(left + self.price / 2 + 12, 2))
		self.assert_owed(0)

	def test_a_card_that_covers_everything_leaves_nothing_to_pay_after_a_code(self):
		"""The card's part goes with the code, off the net total, where the delivery bears nothing: a few cents stayed."""
		for percentage, delivery, vat in product((10, 40, 100), (12, 25), (0, 8.1)):
			with self.subTest(percentage=percentage, delivery=delivery, vat=vat):
				self.quotation = self.create_cart_quotation()  # not the delivery of the case before
				code = self.code_worth(percentage)
				values = {"delivery": delivery, "vat": vat, "included": 0, "custom_discount_codes": code}
				quotation = self.basket(0, self.card(1000), **values)
				self.assertEqual(quotation.apply_discount_on, "Net Total")
				self.assertIn(flt(quotation.grand_total, 2), (0, 0.01))

	def left_after(self, card, order, share: float) -> float:
		"""The balance once `share` of the goods is back."""
		return flt(1000 - order.custom_gift_card_amount + (self.price - 10) * share, 2)

	def test_the_goods_come_back_after_a_code_when_the_card_paid_the_delivery_too(self):
		card = self.card(1000)
		order = self.order(0, card, delivery=12, custom_discount_codes=self.code_worth(10))
		self.take_back(order, 2)
		self.assertEqual(balance_of(card), flt(1000 - order.custom_gift_card_amount + self.price * 0.9, 2))
		self.assert_owed(0)

	def test_a_code_and_a_card_that_paid_everything_leave_no_money_to_owe(self):
		for delivery in (0, 12):
			with self.subTest(delivery=delivery):
				card = self.card(1000)
				order = self.order(0, card, delivery=delivery, custom_discount_codes=self.code_worth(10))
				left, goods = 1000 - order.custom_gift_card_amount, self.price * 0.9
				for part in (goods / 2, goods):
					self.take_back(order)
					self.assertEqual(balance_of(card), flt(left + part, 2))
					self.assert_owed(0)

	def test_a_buyer_above_his_credit_limit_brings_his_goods_back(self):
		frappe.db.set_single_value("Accounts Settings", "credit_controller", None)
		order = self.order(200, self.card(50, SOLD), mode=COD_PAYMENT_MODE)
		with acting_as("accountant"):
			make_sales_invoice(order.name).insert().submit()
		limit = {"doctype": "Customer Credit Limit", "company": order.company, "credit_limit": 1}
		parent = {"parent": self.customer, "parenttype": "Customer", "parentfield": "credit_limits"}
		frappe.get_doc({**limit, **parent}).db_insert()
		self.take_back(order)
		self.assertEqual(self.used_on(order), 100)
		self.assert_owed(-(self.price - 60) / 2)

	def test_a_site_not_migrated_yet_cancels_a_credit_note(self):
		note = self.take_back(self.order())
		with patch.object(returns, "GIVES_BACK", "custom_not_there_yet"):
			self.cancel_the_note(note)
		self.assertEqual(frappe.db.get_value("Sales Invoice", note.name, "docstatus"), 2)

	def test_a_return_that_waited_for_another_one_reads_what_it_wrote(self):
		"""A plain read keeps what its transaction saw first, before the other return: both would give the same part."""
		order = self.order(200, self.card(50, SOLD), qty=3)
		self.take_back(order)
		read, sql, on_submit = [], frappe.db.sql, returns.on_submit

		def remember(query, *args, **kwargs):
			read.append(" ".join(str(query).lower().split()))
			return sql(query, *args, **kwargs)

		def watched(note, method=None):
			with patch.object(frappe.db, "sql", side_effect=remember):
				on_submit(note, method)

		with patch.object(returns, "on_submit", watched):
			self.take_back(order)
		said = {
			"tabsales invoice item": "sales_invoice_item",
			"tabcomment": "reference_name",
			"tabloyalty point entry": "redeem_against",
			"tabsales invoice": "return_against",
		}
		for table, word in said.items():
			reads = [query for query in read if query.startswith("select") and f"from `{table}`" in query]
			reads = [query for query in reads if word in query]
			self.assertTrue(reads, table)
			self.assertEqual([query for query in reads if "for update" not in query], [], table)

	def test_a_return_waits_for_the_card_before_it_writes_the_points(self):
		"""A checkout takes the card, the customer, then the points: a return in another order would block it."""
		order = self.order(200, self.card(50, SOLD))
		seen, sql = [], frappe.db.sql

		def remember(query, *args, **kwargs):
			seen.append(" ".join(str(query).lower().split()))
			return sql(query, *args, **kwargs)

		with patch.object(frappe.db, "sql", side_effect=remember):
			self.take_back(order)
		card = next(
			i for i, query in enumerate(seen) if "`tabcoupon code`" in query and "for update" in query
		)
		buyer = next(i for i, query in enumerate(seen) if "`tabcustomer`" in query and "for update" in query)
		entries = next(
			i for i, query in enumerate(seen) if query.startswith("delete from `tabloyalty point entry`")
		)
		self.assertLess(card, buyer)
		self.assertLess(buyer, entries)


class TestWhatTheReturnsWindowSays(TogetherCase):
	"""neoffice_theme's window announces the money of a return before it is written: skipped where it is not installed."""

	def setUp(self):
		super().setUp()
		if "neoffice_theme" not in frappe.get_installed_apps() or not find_spec(DESK_WINDOW):
			self.skipTest("needs neoffice_theme")
		self.window = frappe.get_module(DESK_WINDOW)
		self.enterContext(patch.object(self.window, "_commit", lambda: None))
		self.clerk = make_staff_user("Stock User")
		frappe.get_doc("User", self.clerk).add_roles("Accounts Manager")

	def bring_one_back(self, note, delivery=0) -> tuple[dict, dict]:
		"""(what the window announces, what it wrote)."""
		lines = [{"row": note.items[0].name, "qty": 1, "reason": "Did not suit"}]
		frappe.set_user(self.clerk)
		said = self.window.preview_return(delivery_note=note.name, lines=lines, delivery=delivery)
		values = {"basis": "Counted", "client_op_id": frappe.generate_hash(length=10), "money": "later"}
		values["delivery"] = delivery
		done = self.window.record_return(delivery_note=note.name, lines=lines, **values)
		frappe.set_user("Administrator")
		return said, done

	def test_it_announces_the_money_it_leaves_to_give_and_what_goes_back_otherwise(self):
		"""An article of two comes back, then the other: half of the points, half of the card, the rest in money."""
		self.basket()
		for kind, by_card, money in (
			(SOLD, 30, self.price - 40),
			(SOLD, 1000, 0),
			(None, 30, self.price - 40),
		):
			with self.subTest(kind=kind, by_card=by_card):
				self.item_code = (
					self.create_item()
				)  # the one before is kept in stock, without a warehouse of its own
				order = self.order(200, self.card(by_card, kind))
				keep_in_stock(order)
				note = ship(order)
				for _article in range(2):
					said, done = self.bring_one_back(note)
					self.assertAlmostEqual(said["give"], money / 2, delta=0.01)
					self.assertEqual(flt(said["give"], 2), flt(done["left_to_give"], 2))
					back = sum(part["amount"] for part in said["otherwise"])
					self.assertAlmostEqual(said["credit"], said["give"] + back, delta=0.001)
					self.assertEqual(said["otherwise"][0], {"amount": 5, "said": "100 points"})
					self.assertEqual(len(said["otherwise"]), 2 if kind == SOLD else 1)
					written = frappe.get_doc("Sales Invoice", done["credit_note"])
					self.assertEqual(returns.tell_the_window(written), said["otherwise"])

	def test_the_delivery_given_back_too_is_announced_as_it_is_written(self):
		"""The box ticked with the last article: with the two credit notes, all that was paid went back."""
		for kind, by_card in product((SOLD, None), (30, 1000)):
			with self.subTest(kind=kind, by_card=by_card):
				self.item_code = (
					self.create_item()
				)  # the one before is kept in stock, without a warehouse of its own
				card = self.card(by_card, kind)
				left = balance_of(card)
				order = self.order(200, card, delivery=12)
				invoice = self.invoice_of(order)
				fee = {"parent": invoice.name, "charge_type": "Actual"}
				frappe.db.set_value("Sales Taxes and Charges", fee, "commera_cart_charge", "delivery")
				paid = flt(invoice.grand_total) - 10 - (left - balance_of(card) if kind == SOLD else 0)
				keep_in_stock(order)
				note, money = ship(order), 0
				for delivery in (0, 1):
					said, done = self.bring_one_back(note, delivery)
					self.assertEqual(flt(said["give"], 2), flt(done["left_to_give"], 2))
					written = frappe.get_doc("Sales Invoice", done["credit_note"])
					self.assertEqual(returns.tell_the_window(written), said["otherwise"])
					money += said["give"]
				self.assertAlmostEqual(money, paid, delta=0.02)
				self.assertEqual(flt(balance_of(card), 2), flt(left, 2))

	def test_the_discount_of_a_return_is_counted_once_whichever_app_comes_first(self):
		"""The window shares it itself, then the shop shares what ERPNext copied whole: never the share of a share."""
		for first, by_the_window in product(application_order.EITHER, (True, False)):
			with self.subTest(first=first, by_the_window=by_the_window), application_order.runs_first(first):
				self.item_code = self.create_item()
				order = self.order(0, self.card(30), custom_discount_codes=self.code_worth(10))
				keep_in_stock(order)
				sold, given_back = (ship(order), self.invoice_of(order)), []
				for _article in range(2):
					if by_the_window:
						_said, done = self.bring_one_back(sold[0])
						names = (done["return"], done["credit_note"])
					else:
						goods = make_return_doc("Delivery Note", sold[0].name)
						goods.items[0].qty = -1
						goods.insert(ignore_permissions=True)
						goods.submit()
						names = (goods.name, *get_credit_notes_written(goods))
					given_back.append(
						[frappe.get_doc(sale.doctype, name) for sale, name in zip(sold, names, strict=True)]
					)
				for sale, backs in zip(sold, zip(*given_back, strict=True), strict=True):
					self.assertGreater(sale.discount_amount, 30)
					for back in backs:
						self.assertAlmostEqual(back.discount_amount, -sale.discount_amount / 2, delta=0.011)
					self.assertEqual(
						flt(sum(back.discount_amount for back in backs), 2), -flt(sale.discount_amount, 2)
					)

	def test_a_sale_the_buyer_still_owes_a_part_of_is_lowered_by_the_money_alone(self):
		order = self.order(200, self.card(30, SOLD), mode=COD_PAYMENT_MODE)
		keep_in_stock(order)
		note = ship(order)
		if not self.invoice_of(order):
			with acting_as("accountant"):
				invoice = make_sales_invoice(order.name)
				invoice.insert()
				invoice.submit()
		said, done = self.bring_one_back(note)
		self.assertEqual((said["case"], done["left_to_give"]), ("reduce", 0))
		self.assertEqual(said["due_after"], flt(self.invoice_of(order).outstanding_amount, 2))


class TestACustomerTheProgramLeavesOut(TogetherCase):
	"""neoffice_theme's list of a program: skipped where it is not installed."""

	def setUp(self):
		super().setUp()
		if not frappe.db.exists("DocType", earning.BANNED):
			self.skipTest("needs neoffice_theme")

	def leave_out(self):
		row = {
			"parent": PROGRAM,
			"parenttype": "Loyalty Program",
			"parentfield": "banned_customers",
			"idx": 1,
		}
		frappe.get_doc({"doctype": earning.BANNED, "customer": self.customer, **row}).db_insert()
		frappe.clear_document_cache("Loyalty Program", PROGRAM)

	def lines_of(self, invoice) -> list:
		filters = {"invoice": invoice.name}
		return frappe.get_all("Loyalty Point Entry", filters=filters, pluck="loyalty_points")

	def test_his_paid_order_is_billed_without_points_and_comes_back(self):
		self.leave_out()
		order = self.order()
		invoice = self.invoice_of(order)
		self.assertTrue(invoice, "paid, the order has its invoice")
		self.assertEqual((self.lines_of(invoice), points_of(self.customer)), ([], 0))
		self.take_back(order)
		self.assertEqual(self.lines_of(invoice), [])

	def test_the_points_he_ordered_with_before_pay_his_invoice(self):
		order = self.order(200, mode=COD_PAYMENT_MODE)
		self.leave_out()
		if not self.invoice_of(order):
			with acting_as("accountant"):
				invoice = make_sales_invoice(order.name)
				invoice.insert()
				invoice.submit()
		self.assertEqual(self.lines_of(self.invoice_of(order)), [-200])


class TestAReturnAfterThePointsServed(TogetherCase):
	def test_the_credit_note_is_written_and_the_balance_never_goes_below_zero(self):
		"""The points this order earned paid the next one: its goods still come back. They were refused."""
		if "neoffice_theme" not in frappe.get_installed_apps():
			self.skipTest("needs neoffice_theme")
		first = self.order()
		earned = points_of(self.customer) - 500
		self.assertGreater(earned, 0)
		second = self.order(500 + earned)
		whole = points_of(self.customer)
		first_note = self.take_back(first, qty=2)
		left = frappe.get_all(
			"Loyalty Point Entry", filters={"customer": self.customer}, pluck="loyalty_points"
		)
		self.assertGreaterEqual(sum(left), 0)
		note = self.take_back(second, qty=2)
		self.assertEqual(points_of(self.customer), 500, "everything came back: neither gained nor lost")
		frappe.db.savepoint("before_the_refusal")
		with self.assertRaisesRegex(frappe.ValidationError, "points"):
			self.cancel_the_note(note)
		frappe.db.rollback(save_point="before_the_refusal")
		self.cancel_the_note(first_note)
		self.cancel_the_note(note)
		self.assertEqual(points_of(self.customer), whole, "as before both returns")

	def test_the_next_points_make_up_for_those_that_served_and_the_buyer_reads_it(self):
		if not frappe.get_hooks(points.MAKE_UP) or not frappe.db.has_column("Loyalty Point Entry", MOVED):
			self.skipTest("needs neoffice_theme")

		shopper = self.shopper()

		def read(tell, *args):
			frappe.set_user(shopper)
			try:
				return tell(*args)
			finally:
				frappe.set_user("Administrator")

		first = self.order()
		earned = points_of(self.customer) - 500
		self.order(500 + earned)
		owed = earned - points_of(self.customer)
		self.assertGreater(owed, 0)
		self.assertIsNone(read(buyer.get_points_page)["to_make_up"])
		self.assertEqual(read(buyer.get_order_points, first.name)["points"], earned)
		self.take_back(first, qty=2)
		self.assertEqual(points_of(self.customer), 0)
		page = read(buyer.get_points_page)
		self.assertIn(f"next {owed} points", page["to_make_up"])
		said = {move["label"]: move["points"] for move in page["moves"]}
		given_back = f"Order {first.name}: items returned, points already used"
		self.assertEqual(said.get(given_back), f"+{points.say_number(owed)}", said)
		self.assertIsNone(read(buyer.get_order_points, first.name), "it gives nothing any more")
		third = self.order()
		self.assertEqual(points_of(self.customer), earned - owed)
		self.assertIn(f"{owed} of them", read(buyer.get_order_points, third.name)["made_up"])
		self.assertIsNone(read(buyer.get_points_page)["to_make_up"])
		self.take_back(third, qty=2)
		self.assertEqual(points_of(self.customer), 0)
		self.assertIn(f"next {owed} points", read(buyer.get_points_page)["to_make_up"])

	def assert_worth(self, given, user_of_points, kept, said):
		"""What the sales still give, less what one still uses: below zero, it is to make up. `kept`: {order: the part kept}."""
		worth = given - self.used_on(user_of_points)
		for order, part in kept.items():
			line = {"invoice": self.invoice_of(order).name, "redeem_against": ["is", "not set"]}
			earned, at_sale = frappe.db.get_value("Loyalty Point Entry", line, ["loyalty_points", AT_SALE])
			worth += math.floor((at_sale or earned) * part + 1e-6)
		left = points.read_make_up(self.customer, PROGRAM, user_of_points.company)["left"]
		self.assertEqual((points_of(self.customer), left), (max(worth, 0), max(-worth, 0)), said)

	def test_the_points_of_an_order_that_made_up_for_those_it_used(self):
		"""Half of it comes back, then somebody cancels the journal of that credit note: its own points cannot pay it, those
		it was paid with are found again."""
		if not frappe.get_hooks(points.MAKE_UP) or not frappe.db.has_column("Loyalty Point Entry", MOVED):
			self.skipTest("needs neoffice_theme")
		first = self.order(qty=4)
		earned = points_of(self.customer) - 500
		given = 10 + earned % 2
		self.assertGreater(earned, given)
		frappe.db.set_value(
			"Loyalty Point Entry", {"customer": self.customer, "loyalty_points": 500}, "loyalty_points", given
		)
		second = self.order(given + earned, qty=6)
		frappe.db.savepoint("each_order")
		for app in application_order.EITHER:
			with self.subTest(first=app), application_order.runs_first(app):
				frappe.db.rollback(save_point="each_order")
				kept = {first: 0, second: 1}
				self.take_back(first, qty=4)
				self.assert_worth(given, second, kept, "the first comes back")
				note = self.take_back(second, qty=3)
				kept[second] = 0.5
				self.assertEqual(self.used_on(second), (given + earned) / 2)
				self.assert_worth(given, second, kept, "half of the second")
				gift = (given + earned) // 2
				give_points(self.customer, gift)
				self.assert_worth(given + gift, second, kept, "points given by the house")
				with acting_as("accountant"):
					frappe.get_doc("Journal Entry", {"custom_commera_credit_note": note.name}).cancel()
				self.assertEqual(self.used_on(second), given + earned)
				self.assert_worth(given + gift, second, kept, "the journal is cancelled")

	def test_what_makes_up_is_asked_again_with_each_return(self):
		"""In either order of the two applications, the order still open or closed since."""
		if not frappe.get_hooks(points.MAKE_UP) or not frappe.db.has_column("Loyalty Point Entry", MOVED):
			self.skipTest("needs neoffice_theme")
		first = self.order()
		earned = points_of(self.customer) - 500
		second = self.order(500 + earned)
		third = self.order()

		def check(said):
			self.assert_worth(500, second, kept, said)

		for app, closed in product(application_order.EITHER, (False, True)):
			with self.subTest(first=app, closed=closed), application_order.runs_first(app):
				frappe.db.savepoint("each_order")
				kept = {first: 1, second: 1, third: 1}
				check("before")
				if closed:
					frappe.get_doc("Sales Order", second.name).update_status("Closed")
				kept[first] = 0
				first_note = self.take_back(first, qty=2)
				check("the first comes back")
				kept[second] = 0.5
				note = self.take_back(second)
				self.assertEqual(self.used_on(second), (500 + earned) / 2)
				check("half of the second")
				kept[third] = 0
				third_note = self.take_back(third, qty=2)
				check("the third")
				self.cancel_the_note(third_note)
				kept[third] = 1
				check("the third is kept")
				frappe.db.savepoint("the_journal")
				with acting_as("accountant"):
					frappe.get_doc("Journal Entry", {"custom_commera_credit_note": note.name}).cancel()
				self.assertEqual(self.used_on(second), 500 + earned)
				check("the points of the half are used again, by its journal")
				frappe.db.rollback(save_point="the_journal")
				self.cancel_the_note(note)
				kept[second] = 1
				check("the second is kept")
				self.cancel_the_note(first_note)
				kept[first] = 1
				check("the first is kept")
				frappe.db.rollback(save_point="each_order")
