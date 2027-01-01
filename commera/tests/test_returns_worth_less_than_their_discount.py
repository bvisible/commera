# //// Neoffice — added file (no upstream equivalent)
"""ERPNext refuses a discount above the goods of a document. A return copies the whole discount of what was sold."""

import frappe
from erpnext.controllers.sales_and_purchase_return import make_return_doc
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.commera_loyalty.cart import take_off
from commera.orders.desk_returns import get_shop_return
from commera.platform.compat import make_delivery_note, make_sales_invoice
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_discount_codes import CAP_RATE, SHIRT_RATE, DiscountCodeTestCase

SOLD = SHIRT_RATE + CAP_RATE
WHO = {"Sales Invoice": "accountant", "Delivery Note": "warehouse"}


class TestADiscountAboveTheGoodsThatComeBack(DiscountCodeTestCase):
	def sell(self, code: str | None, discount: float | None = None, lines: dict | None = None):
		"""One of each, billed. `discount`: the whole of it, with what the staff adds to the code."""
		lines = lines or {self.shirt: 1, self.cap: 1}
		order = self.place_order(self.create_quotation(lines, (code,) if code else ()))
		if discount:
			order.discount_amount = discount
			order.save(ignore_permissions=True)
		order.submit()
		invoice = make_sales_invoice(order.name)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		return order, invoice

	def deliver(self, order):
		before = frappe.db.get_single_value("Stock Settings", "allow_negative_stock")
		self.addCleanup(frappe.db.set_single_value, "Stock Settings", "allow_negative_stock", before)
		frappe.db.set_single_value("Stock Settings", "allow_negative_stock", 1)
		parcel = make_delivery_note(order.name)
		for row in parcel.items:
			row.allow_zero_valuation_rate = 1
		parcel.insert(ignore_permissions=True)
		parcel.submit()
		return parcel

	def bring_back(self, document, item_code: str, typed: float | None = None):
		"""As ERPNext's own button does, and the theme's returns window for a parcel. `typed`: before the first save."""
		back = make_return_doc(document.doctype, document.name)
		back.items = [self.get_line(back, item_code)]
		if typed is not None:
			back.discount_amount = typed
		with acting_as(WHO[document.doctype]):
			back.insert()
		return back

	def hand_in(self, back):
		with acting_as(WHO[back.doctype]):
			back.submit()

	def take_in(self, parcel, invoice, item_code: str):
		"""The warehouse takes the goods in, and the shop writes the credit note."""
		self.hand_in(self.bring_back(parcel, item_code))
		return frappe.get_last_doc("Sales Invoice", {"return_against": invoice.name})

	def test_a_return_made_at_the_desk_takes_the_share_of_its_goods(self):
		worth = CAP_RATE + 25
		order, invoice = self.sell(self.create_code(amount=worth))
		share = flt(worth * CAP_RATE / SOLD, 2)
		for document in (self.deliver(order), invoice):
			with self.subTest(doctype=document.doctype):
				back = self.bring_back(document, self.cap)
				self.assertEqual(flt(back.discount_amount), -share)
				self.assertEqual(flt(back.net_total), -(CAP_RATE - share))
				back.save(ignore_permissions=True)
				self.assertEqual(flt(back.discount_amount), -share)

	def test_the_share_is_there_before_another_app_counts_the_totals(self):
		"""The theme does in before_validate. ERPNext's refusal stayed on the screen of a return that was saved."""
		worth = CAP_RATE + 25
		order, invoice = self.sell(self.create_code(amount=worth))
		for document in (self.deliver(order), invoice):
			with self.subTest(doctype=document.doctype):
				back = make_return_doc(document.doctype, document.name)
				back.items = [self.get_line(back, self.cap)]
				with acting_as(WHO[document.doctype]):
					back.run_method("before_insert")
					back.run_method("calculate_taxes_and_totals")
				self.assertEqual(flt(back.discount_amount), -flt(worth * CAP_RATE / SOLD, 2))

	def test_the_share_follows_what_another_app_changes_after_it(self):
		"""The theme takes a payment fee off the return, and ERPNext refused the share counted with it."""
		_order, invoice = self.sell(None, discount=26)
		back = make_return_doc(invoice.doctype, invoice.name)
		lines = {item: self.get_line(back, item) for item in (self.shirt, self.cap)}
		for item, rate in ((self.shirt, SHIRT_RATE), (self.cap, CAP_RATE)):
			back.items = [lines[item]]
			with acting_as(WHO[back.doctype]):
				back.run_method("before_validate" if item == self.cap else "before_insert")
			self.assertEqual(flt(back.discount_amount), -flt(26 * rate / SOLD, 2))

	def test_what_a_gift_card_paid_is_shared_the_same_way(self):
		"""It is a discount of the order with no code."""
		order, invoice = self.sell(None, discount=100)
		for document in (self.deliver(order), invoice):
			with self.subTest(doctype=document.doctype):
				back = self.bring_back(document, self.cap)
				self.assertEqual(flt(back.discount_amount), -flt(100 * CAP_RATE / SOLD, 2))

	def test_the_two_returns_of_a_sale_give_its_whole_discount_back(self):
		order, _invoice = self.sell(self.create_code(amount=CAP_RATE + 25))
		parcel = self.deliver(order)
		notes = []
		for item_code in (self.cap, self.shirt):
			notes.append(self.bring_back(parcel, item_code))
			self.hand_in(notes[-1])
		self.assertEqual(flt(sum(flt(note.discount_amount) for note in notes), 2), -(CAP_RATE + 25))

	def test_a_discount_under_the_goods_is_shared_too(self):
		"""ERPNext gave the whole of it to the first article that came back, and nothing to the next one."""
		for doctype in ("Delivery Note", "Sales Invoice"):
			with self.subTest(doctype=doctype):
				order, document = self.sell(
					None, discount=26
				)  # a sale each: the parcel's return is billed by the shop
				if doctype == "Delivery Note":
					document = self.deliver(order)
				first = self.bring_back(document, self.cap)
				self.assertEqual(flt(first.discount_amount), -flt(26 * CAP_RATE / SOLD, 2))
				self.hand_in(first)
				last = self.bring_back(document, self.shirt)
				self.assertEqual(flt(last.discount_amount), -flt(26 * SHIRT_RATE / SOLD, 2))

	def test_an_amount_somebody_typed_is_left(self):
		"""With a code, the return still carried the sale's part of it above zero: 5 typed gave 53 back for 40."""
		for code, discount in ((None, 26), (self.create_code(amount=26), None)):
			_order, invoice = self.sell(code, discount)
			for typed in (-5, 0, -8):
				with self.subTest(code=bool(code), typed=typed):
					back = self.bring_back(invoice, self.cap, typed)
					self.assertEqual(flt(back.discount_amount), typed)
					self.assertEqual(flt(back.net_total), -(CAP_RATE + typed))
					back.save(ignore_permissions=True)
					self.assertEqual(flt(back.discount_amount), typed)

	def test_an_amount_typed_on_the_draft_is_left_even_when_it_is_the_whole(self):
		_order, invoice = self.sell(None, discount=26)
		back = self.bring_back(invoice, self.cap)
		back.discount_amount = -26
		for _save in range(2):
			back.save(ignore_permissions=True)
			self.assertEqual(flt(back.discount_amount), -26)

	def test_a_draft_whose_quantity_changes_takes_its_new_share(self):
		"""The share of one article stayed on a draft of two: more was given back than was paid."""
		for code, discount in ((None, 30), (self.create_code(amount=30), None)):
			_order, invoice = self.sell(code, discount, lines={self.shirt: 3})
			back = self.bring_back(invoice, self.shirt)
			for qty in (1, 2, 3, 1):
				with self.subTest(code=bool(code), qty=qty):
					back.items[0].qty = -qty
					back.save(ignore_permissions=True)
					self.assertEqual(flt(back.discount_amount), -10 * qty)

	def test_the_last_return_takes_what_an_amount_typed_before_it_left(self):
		"""The share of a code goes by the goods, and forgot it: 112 given back on 104 paid, or 86."""
		for typed in (0, -CAP_RATE, None):
			with self.subTest(typed=typed):
				_order, invoice = self.sell(self.create_code(amount=52))
				back = [self.bring_back(invoice, self.cap, typed)]
				self.hand_in(back[0])
				back.append(self.bring_back(invoice, self.shirt))
				back[1].save(ignore_permissions=True)
				self.assertEqual(flt(sum(flt(note.discount_amount) for note in back), 2), -52)

	def test_no_return_takes_more_than_the_earlier_ones_left(self):
		"""The whole code typed on the first, the next ones took their share of it again: 91.67 back on 109 paid. And 114 back
		on 78, when the first took nothing of a code worth more than the article that was left."""
		socks = self.create_item(5)
		cases = (
			(26, {self.cap: -26, self.shirt: None, socks: None}, 109),
			(52, {self.shirt: 0, self.cap: None}, SHIRT_RATE),
			# The socks are worth too little for what the shirt left: the cap takes it.
			(26, {self.shirt: 0, self.cap: None, socks: None}, 109),
		)
		for worth, typed, back in cases:
			with self.subTest(worth=worth):
				_order, invoice = self.sell(self.create_code(amount=worth), lines=dict.fromkeys(typed, 1))
				given = 0
				for item_code, amount in typed.items():
					note = self.bring_back(invoice, item_code, amount)
					self.hand_in(note)
					given -= flt(note.net_total)
				self.assertEqual(flt(given, 2), back)

	def test_a_parcel_comes_back_after_a_note_typed_by_hand(self):
		"""The shop put on the socks what the note had left of the code, and ERPNext refused the return of the parcel."""
		socks = self.create_item(5)
		lines = {self.shirt: 1, self.cap: 1, socks: 1}
		order, invoice = self.sell(self.create_code(amount=26), lines=lines)
		parcel = self.deliver(order)
		self.hand_in(self.bring_back(invoice, self.shirt, 0))
		self.hand_in(self.bring_back(parcel, socks))
		filters = {"return_against": invoice.name, "docstatus": 1}
		notes = frappe.get_all("Sales Invoice", filters=filters, pluck="net_total", order_by="creation")
		self.assertEqual(
			[flt(amount) for amount in notes],
			[-SHIRT_RATE, -(5 - flt(26 * 5 / 135, 2))],
		)

	def test_the_returns_window_counts_what_a_note_typed_by_hand_left(self):
		"""It wrote 18.29 on the socks, and ERPNext refused the credit note."""
		socks = self.create_item(5)
		lines = {self.shirt: 1, self.cap: 1, socks: 1}
		order, invoice = self.sell(self.create_code(amount=26), lines=lines)
		window = get_shop_return(self.deliver(order))
		self.hand_in(self.bring_back(invoice, self.shirt, 0))
		note = window.make_credit_note(invoice.name)
		note.items = [self.get_line(note, socks)]
		window.count_credit_note(note)
		said = flt(note.grand_total)
		window.write_credit_note(note)
		self.assertEqual((said, flt(note.grand_total)), (-4.04, -4.04))

	def test_a_draft_saved_before_another_return_takes_what_that_one_left(self):
		"""Its share was counted before: 112 given back on 104 paid after a code, 102.31 on 90 after a gift card."""
		for code, worth in ((self.create_code(amount=26), 26), (None, 40)):
			with self.subTest(code=bool(code)):
				_order, invoice = self.sell(code, None if code else worth)
				draft = self.bring_back(invoice, self.shirt)
				self.assertEqual(flt(draft.discount_amount), -flt(worth * SHIRT_RATE / SOLD, 2))
				self.hand_in(self.bring_back(invoice, self.cap, 0))
				self.hand_in(draft)
				self.assertEqual(flt(draft.discount_amount), -worth)

	def test_what_the_screen_said_is_what_is_submitted(self):
		"""The amount somebody typed on a draft was counted again when it was submitted: 30 saved, 40 given back."""
		cases = (
			(None, (self.shirt, None), (self.cap, -10)),
			# As much as the share of the shirt: nothing says that it was typed.
			(self.create_code(amount=26), (self.cap, 0), (self.shirt, -18)),
		)
		for code, (first, before), (last, typed) in cases:
			with self.subTest(code=bool(code)):
				_order, invoice = self.sell(code)
				self.hand_in(self.bring_back(invoice, first, before))
				draft = self.bring_back(invoice, last, typed)
				self.assertEqual(flt(draft.discount_amount), typed)
				self.hand_in(draft)
				self.assertEqual(flt(draft.discount_amount), typed)

	def test_the_shops_own_credit_note_has_its_share(self):
		worth = CAP_RATE + 25
		order, invoice = self.sell(self.create_code(amount=worth))
		note = self.take_in(self.deliver(order), invoice, self.cap)
		share = flt(worth * CAP_RATE / SOLD, 2)
		self.assertEqual((note.docstatus, flt(note.discount_amount)), (1, -share))
		self.assertEqual(flt(note.net_total), -(CAP_RATE - share))

	def test_free_articles_come_back_one_after_the_other(self):
		"""The second one could not: its part of a sale of 0 was divided by zero."""
		order, invoice = self.sell(None, lines=dict.fromkeys((self.create_item(0), self.create_item(0)), 1))
		parcel = self.deliver(order)
		for line in order.items:
			note = self.take_in(parcel, invoice, line.item_code)
			self.assertEqual((note.docstatus, flt(note.grand_total)), (1, 0))

	def test_drafts_saved_together_give_the_whole_code_back(self):
		"""Each is saved before another is submitted: the last one still takes the cent that is left."""
		article = self.create_item(30)
		_order, invoice = self.sell(self.create_code(amount=10), lines={article: 3})
		drafts = []
		for _note in range(3):
			back = make_return_doc(invoice.doctype, invoice.name)
			back.items[0].qty = -1
			drafts.append(back.insert(ignore_permissions=True))
		for draft in drafts:
			self.hand_in(draft)
		self.assertEqual(flt(sum(flt(draft.discount_amount) for draft in drafts), 2), -10)

	def test_an_amount_typed_with_other_lines_is_left(self):
		"""The code's part of the whole sale stayed on the draft of one article: 5 typed gave 53 back for 40."""
		_order, invoice = self.sell(self.create_code(amount=26))
		self.enterContext(acting_as(WHO[invoice.doctype]))
		back = make_return_doc(invoice.doctype, invoice.name)
		back.insert()
		back.items = [self.get_line(back, self.cap)]
		back.discount_amount = -5
		for _save in range(2):
			back.save()
			self.assertEqual((flt(back.discount_amount), flt(back.net_total)), (-5, -(CAP_RATE - 5)))

	def test_a_percentage_somebody_typed_is_left(self):
		"""10 % typed on a new return gave 54 back for 40."""
		_order, invoice = self.sell(self.create_code(amount=26))
		self.enterContext(acting_as(WHO[invoice.doctype]))
		back = make_return_doc(invoice.doctype, invoice.name)
		back.items = [self.get_line(back, self.cap)]
		back.additional_discount_percentage = 10
		back.insert()
		for _save in range(2):
			self.assertEqual(flt(back.net_total), -flt(CAP_RATE * 0.9, 2))
			back.save()

	def test_a_free_article_takes_nothing_of_the_discount(self):
		"""It took the whole of it, and the article that was paid came back without its discount."""
		_order, invoice = self.sell(None, discount=26, lines={self.shirt: 1, self.create_item(0): 1})
		free = next(row.item_code for row in invoice.items if row.item_code != self.shirt)
		for item_code, share in ((free, 0), (self.shirt, 26)):
			back = self.bring_back(invoice, item_code)
			self.assertEqual(flt(back.discount_amount), -share)
			self.hand_in(back)

	def test_the_whole_sale_that_comes_back_is_taken_off_what_the_invoice_asks(self):
		"""ERPNext compares the two before it counts the note: with the code still off, it kept them apart."""
		_order, invoice = self.sell(self.create_code(amount=26))
		back = make_return_doc(invoice.doctype, invoice.name)
		back.update_outstanding_for_self = 0
		back.insert(ignore_permissions=True)
		self.hand_in(back)
		self.assertEqual((flt(back.discount_amount), back.update_outstanding_for_self), (-26, 0))
		self.assertEqual(flt(frappe.db.get_value(invoice.doctype, invoice.name, "outstanding_amount")), 0)

	def test_a_cart_paid_whole_by_two_discounts_is_saved(self):
		"""The staff's discount and a code: 39.900000000000006 again, on the cart."""
		cap = self.create_item(39.9)
		quotation = self.create_quotation({cap: 1}, (self.create_code(amount=31.92),))
		quotation.discount_amount = 7.98 + 31.92  # the whole of it, with the code's
		with acting_as("sales_user"):
			quotation.save()
		self.assertEqual((flt(quotation.discount_amount), flt(quotation.grand_total)), (39.9, 0))

	def test_goods_paid_whole_by_their_discounts_are_credited_for_nothing(self):
		"""7.98 of the code and 31.92 of the rest are 39.900000000000006 for a computer, and the goods 39.90."""
		self.shirt, self.cap = self.create_item(79), self.create_item(39.9)
		order, invoice = self.sell(self.create_code(percentage=20), discount=118.9)

		note = self.take_in(self.deliver(order), invoice, self.cap)

		self.assertEqual((flt(note.discount_amount), flt(note.grand_total)), (-39.9, 0))


class TestACardThatPaysTheRest(IntegrationTestCase):
	def test_a_code_and_a_card_never_pass_the_total(self):
		"""7.98 and 40.92 are 48.900000000000006 for a computer, and ERPNext refuses that on 48.90."""

		class Cart(frappe._dict):
			def set(self, field, value):
				self[field] = value

			def precision(self, field):
				return 2

			def calculate_taxes_and_totals(self):
				self.seen = self.discount_amount

		cart = Cart(discount_amount=7.98, apply_discount_on="Grand Total")
		take_off(cart, 40.92, 40.92, 100)
		self.assertEqual(cart.seen, 48.9)
