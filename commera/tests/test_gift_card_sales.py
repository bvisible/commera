# //// Neoffice — added file (no upstream equivalent). The shop's gift cards are created when their sale is paid.
"""Selling the gift card item of the shop: one card per unit once the invoice is paid, never before, never twice.
The sale's cancel or credit note takes the unspent cards back, and refuses once one was spent."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_months, flt, getdate, today

from commera.commera_loyalty import ledger, sales
from commera.commera_loyalty.product import get_gift_card_offer
from commera.discounts.codes import add_code
from commera.refunds import settle
from commera.tests import shop_discounts
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_offline_payments import make_staff
from commera.tests.test_swiss_payments import ensure_bank_account

CARD_ITEM = "ZZ-SHOP-GIFT-CARD"


def offer_cards():
	"""The shop sells its gift card item."""
	if not frappe.db.exists("Item", CARD_ITEM):
		item = {"doctype": "Item", "item_code": CARD_ITEM, "item_group": hooks.ITEM_GROUP, "stock_uom": "Nos"}
		frappe.get_doc({**item, "is_stock_item": 0}).insert(ignore_permissions=True)
	settings = frappe.get_single("Commera Gift Card Settings")
	settings.update({"gift_card_item": CARD_ITEM, "amounts": "50,100", "valid_months": 24})
	settings.save(ignore_permissions=True)


def get_discount_account() -> str:
	filters = {"company": hooks.COMPANY, "root_type": "Expense", "is_group": 0, "disabled": 0}
	return frappe.db.get_value("Account", filters)


def make_other_item() -> str:
	other = {
		"doctype": "Item",
		"item_code": "ZZ-NOT-A-CARD",
		"item_group": hooks.ITEM_GROUP,
		"stock_uom": "Nos",
	}
	user = frappe.session.user
	frappe.set_user("Administrator")
	frappe.get_doc({**other, "is_stock_item": 0}).insert(ignore_permissions=True, ignore_if_duplicate=True)
	frappe.set_user(user)
	return other["item_code"]


class GiftCardSaleCase(IntegrationTestCase):
	create_customer = hooks.TestPaymentHookIdempotency.create_customer

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	def setUp(self):
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		ensure_bank_account()
		self.customer = self.create_customer()
		offer_cards()
		staff = make_staff()
		frappe.get_doc("User", staff).add_roles("Accounts Manager")  # cancelling a sale takes it
		frappe.set_user(staff)

	def sell(self, rate=100, qty=1, item=CARD_ITEM, other=None, more=(), **values):
		invoice = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": hooks.COMPANY,
				"customer": self.customer,
				"items": [{"item_code": code, "qty": qty, "rate": rate} for code in (item, other) if code]
				+ [{"item_code": item, "qty": 1, "rate": value} for value in more],
				**values,
			}
		)
		invoice.insert()
		invoice.submit()
		return invoice

	def pay(self, invoice, amount=None):
		entry = get_payment_entry(
			"Sales Invoice", invoice.name, party_amount=amount, bank_account=hooks.DEFAULT_CASH_ACCOUNT
		)
		entry.reference_no, entry.reference_date = "ZZ", today()
		entry.insert()
		entry.submit()
		invoice.reload()
		return entry

	def cancel(self, invoice):
		frappe.set_user("Administrator")
		for name in frappe.get_all(
			"Payment Entry Reference", {"reference_name": invoice.name, "docstatus": 1}, pluck="parent"
		):
			frappe.get_doc("Payment Entry", name).cancel()
		frappe.set_user(make_staff())
		invoice.reload()
		invoice.cancel()

	def give_back(self, invoice, line=0, qty=1, by_itself=True, by_hand=False, matched=True, rate=None):
		"""The office credits one line of a sale: ERPNext takes it off the invoice, or a journal does after. A line typed
		by hand names no line of the sale."""
		credit = make_sales_return(invoice.name)
		credit.items = [row for row in credit.items if row.sales_invoice_item == invoice.items[line].name]
		credit.items[0].qty = -qty
		if by_hand:
			credit.items[0].sales_invoice_item = None
		if rate is not None:
			credit.items[0].rate = rate
		credit.update_outstanding_for_self = int(not by_itself)
		credit.calculate_taxes_and_totals()  # as the desk does before it saves
		credit.insert()
		credit.submit()
		if matched and not by_itself:
			settle(invoice.name, credit.name)
		return credit

	def cards(self, invoice):
		return frappe.get_all(
			"Coupon Code",
			{sales.SOLD_INVOICE: invoice.name},
			["name", "coupon_code", "customer", "coupon_type", "valid_upto", ledger.BALANCE],
			order_by="creation asc",
		)

	def balances(self, invoice):
		return [flt(card.get(ledger.BALANCE)) for card in self.cards(invoice)]


class TestSellingAGiftCard(GiftCardSaleCase):
	def test_a_card_the_webshop_sells_is_offered_here_and_minted_there(self):
		with patch.object(sales, "is_sold_by_webshop", return_value=True, create=True):
			offer = get_gift_card_offer()
			invoice = self.sell()
			self.pay(invoice)
		self.assertEqual(offer and offer["item_code"], CARD_ITEM)
		self.assertEqual(self.cards(invoice), [])

	def test_an_unpaid_sale_creates_no_card(self):
		invoice = self.sell()
		self.assertEqual(self.cards(invoice), [])

	def test_payment_creates_one_card_per_unit(self):
		invoice = self.sell(rate=50, qty=2)
		self.pay(invoice)
		cards = self.cards(invoice)
		self.assertEqual(self.balances(invoice), [50, 50])
		self.assertNotEqual(cards[0].coupon_code, cards[1].coupon_code)
		self.assertEqual(cards[0].customer, self.customer)
		self.assertEqual(cards[0].coupon_type, "Gift Card")
		self.assertEqual(getdate(cards[0].valid_upto), getdate(add_months(today(), 24)))
		self.assertTrue(ledger.get_card(cards[0].coupon_code))

	def test_running_twice_creates_no_second_card(self):
		invoice = self.sell()
		self.pay(invoice)
		sales.mint_for(invoice)
		self.assertEqual(len(self.cards(invoice)), 1)

	def test_a_code_on_the_whole_sale_lowers_the_card(self):
		values = {"title": "ZZ twenty", "discount_type": "Amount Off Order", "applies_to": "All Products"}
		discount = shop_discounts.create({**values, "value_type": "Percentage", "value": 20})
		code = add_code(discount, f"zz{frappe.generate_hash(length=8)}")
		invoice = self.sell(custom_discount_codes=code)
		self.pay(invoice)
		self.assertEqual((flt(invoice.grand_total), self.balances(invoice)), (80, [80]))

	def test_any_discount_on_the_whole_sale_lowers_the_card(self):
		"""Typed at the desk or given by a rule of ERPNext, it is in no code: the card held 100 and was paid 90."""
		vat = {"charge_type": "On Net Total", "account_head": get_discount_account(), "description": "ZZ"}
		held = [{**vat, "rate": 8.1, "included_in_print_rate": 1}]
		for values in (
			{"apply_discount_on": "Net Total", "discount_amount": 10},
			{"apply_discount_on": "Grand Total", "discount_amount": 10},
			{"apply_discount_on": "Grand Total", "additional_discount_percentage": 10},
			{"apply_discount_on": "Grand Total", "discount_amount": 10, "is_cash_or_non_trade_discount": 1},
			{"apply_discount_on": "Grand Total", "discount_amount": 10, "taxes": held},
			{"apply_discount_on": "Net Total", "additional_discount_percentage": 10, "taxes": held},
		):
			with self.subTest(**values):
				if values.get("is_cash_or_non_trade_discount"):
					values["additional_discount_account"] = get_discount_account()
				invoice = self.sell(**values)
				self.pay(invoice)
				self.assertEqual((flt(invoice.grand_total), self.balances(invoice)), (90, [90]))

	def test_the_worth_of_a_card_sold_with_vat_is_what_was_paid_to_the_cent(self):
		vat = {"charge_type": "On Net Total", "account_head": get_discount_account(), "description": "ZZ"}
		held = {"taxes": [{**vat, "rate": 8.1, "included_in_print_rate": 1}]}
		invoice = self.sell(rate=50, apply_discount_on="Grand Total", discount_amount=5, **held)
		self.pay(invoice)
		self.assertEqual((flt(invoice.grand_total), self.balances(invoice)), (45, [45]))
		on_top = {"taxes": [{**vat, "rate": 8.1}]}
		invoice = self.sell(apply_discount_on="Net Total", discount_amount=10, **on_top)
		self.pay(invoice)
		self.assertEqual((flt(invoice.net_total), self.balances(invoice)), (90, [90]))

	def test_a_discount_is_shared_between_the_card_and_the_other_goods(self):
		invoice = self.sell(other=make_other_item(), apply_discount_on="Net Total", discount_amount=20)
		self.pay(invoice)
		self.assertEqual(self.balances(invoice), [90])

	def test_a_card_billed_with_another_order_is_worth_what_its_own_order_paid(self):
		"""ERPNext leaves each order its discount, on its lines: spread on both, 20 off the other goods lowered the card."""
		other = make_other_item()
		for on_the_card, on_the_goods in ((0, 20), (20, 0), (20, 20)):
			with self.subTest(on_the_card=on_the_card, on_the_goods=on_the_goods):
				borne = zip((CARD_ITEM, other), (on_the_card, on_the_goods), strict=True)
				lines = [
					{"item_code": code, "qty": 1, "rate": 100, "mapped_additional_discount_amount": off}
					for code, off in borne
				]
				invoice = self.sell(items=lines)
				self.pay(invoice)
				self.assertEqual(self.balances(invoice), [100 - on_the_card])

	def test_a_gift_card_that_paid_the_other_order_lowers_nothing_here(self):
		for on_the_card, on_the_goods, by_card, worth in (
			(20, 50, {"B": 50}, 80),
			(50, 20, {"A": 50}, 100),
			(20, 20, {"B": 20}, 80),
		):
			with self.subTest(on_the_card=on_the_card, on_the_goods=on_the_goods, by_card=by_card):
				lines = [
					{
						"sales_order": order,
						"base_rate": 100,
						"net_amount": 100 - off,
						"distributed_discount_amount": off,
						"mapped_additional_discount_amount": off,
					}
					for order, off in (("A", on_the_card), ("B", on_the_goods))
				]
				off = on_the_card + on_the_goods
				values = {"apply_discount_on": "Net Total", "discount_amount": off, "net_total": 200 - off}
				invoice = frappe.get_doc({"doctype": "Sales Invoice", "items": lines, **values})

				def paid(discount, orders, by_card=by_card):
					return min(sum(by_card.get(order, 0) for order in orders), discount)

				with patch.object(sales, "get_card_part_of", side_effect=paid):
					self.assertEqual(sales.get_value(invoice, invoice.items[0]), worth)

	def test_a_line_typed_by_hand_takes_back_the_card_of_a_sale_with_a_discount(self):
		for rate in (50, 40):  # the price of the line, and one near it
			with self.subTest(rate=rate):
				invoice = self.sell(more=(50,), apply_discount_on="Net Total", discount_amount=15)
				self.pay(invoice)
				self.assertEqual(sorted(self.balances(invoice)), [45, 90])
				self.give_back(invoice, line=1, by_hand=True, matched=False, rate=rate)
				self.assertEqual(sorted(self.balances(invoice)), [0, 90])

	def test_a_card_already_paid_is_made_when_the_rest_of_its_sale_is_given_back(self):
		"""The buyer sent the other article back and paid for the card alone, before the shop wrote the return."""
		for by_itself in (True, False):
			with self.subTest(by_itself=by_itself):
				invoice = self.sell(other=make_other_item())
				self.pay(invoice, 100)
				self.assertEqual(self.cards(invoice), [])

				self.give_back(invoice, line=1, by_itself=by_itself)

				self.assertEqual(self.balances(invoice), [100])

	def test_a_card_given_back_before_it_was_paid_is_never_made(self):
		for by_itself in (True, False):
			with self.subTest(by_itself=by_itself):
				invoice = self.sell(qty=3)
				self.give_back(invoice, by_itself=by_itself)
				self.assertEqual(self.cards(invoice), [])

				self.pay(invoice)
				self.assertEqual(self.balances(invoice), [100, 100])

				self.give_back(invoice)
				sales.mint_for(invoice.reload())
				self.assertEqual(sorted(self.balances(invoice)), [0, 100])

	def test_a_sale_given_back_whole_before_it_was_paid_makes_no_card(self):
		for by_hand in (False, True):
			with self.subTest(by_hand=by_hand):
				invoice = self.sell(qty=2)
				self.give_back(invoice, qty=2, by_hand=by_hand)
				self.assertEqual(self.cards(invoice), [])

	def test_a_card_given_back_by_hand_is_not_made_once_the_rest_is_paid(self):
		invoice = self.sell(qty=2)
		self.give_back(invoice, by_hand=True)
		self.pay(invoice)
		self.assertEqual(self.balances(invoice), [100])

	def test_a_credit_note_never_turns_on_a_card_whose_payment_was_cancelled(self):
		"""The transfer never came: the card was off, and the credit note of the sale gave it its 100 again."""
		for by_itself in (True, False):
			for by_hand in (True, False):
				with self.subTest(by_itself=by_itself, by_hand=by_hand):
					invoice = self.sell()
					self.pay(invoice).cancel()
					self.assertEqual(self.balances(invoice), [0])

					credit = self.give_back(invoice, by_itself=by_itself, by_hand=by_hand)
					self.assertEqual(self.balances(invoice), [0])

					credit.reload().cancel()  # a mistake: the buyer pays at last
					self.assertEqual(self.balances(invoice), [0])
					self.pay(invoice.reload())
					self.assertEqual(self.balances(invoice), [100])

	def test_a_payment_after_one_card_was_given_back_turns_on_the_other_alone(self):
		invoice = self.sell(qty=2)
		self.pay(invoice).cancel()
		self.give_back(invoice)
		self.assertEqual(self.balances(invoice), [0, 0])
		self.pay(invoice.reload())
		self.assertEqual(sorted(self.balances(invoice)), [0, 100])

	def test_a_card_goes_off_when_the_credit_note_that_had_settled_its_sale_is_cancelled(self):
		invoice = self.sell(other=make_other_item())
		self.pay(invoice, 100)
		credit = self.give_back(invoice, line=1)
		self.assertEqual(self.balances(invoice), [100])

		credit.cancel()
		self.assertEqual(self.balances(invoice), [0])
		self.pay(invoice.reload())
		self.assertEqual(self.balances(invoice), [100])

	def test_a_credit_note_cancelled_after_the_whole_sale_was_paid_makes_the_card_it_had_kept_back(self):
		"""More than was still owed: ERPNext gives the note a balance of its own, and the buyer pays all the same."""
		invoice = self.sell(qty=2)
		self.pay(invoice, 150)
		credit = self.give_back(invoice, by_itself=False, matched=False)
		self.pay(invoice.reload())
		self.assertEqual(self.balances(invoice), [100])

		credit.reload().cancel()
		self.assertEqual(self.balances(invoice), [100, 100])

	def test_a_credit_note_made_by_mistake_is_cancelled_though_a_card_was_used(self):
		invoice = self.sell(other=make_other_item())
		self.pay(invoice, 100)
		credit = self.give_back(invoice, line=1)
		ledger.spend(self.cards(invoice)[0].name, 30, "ZZ-ORDER")

		credit.reload().cancel()
		self.assertEqual(self.balances(invoice), [70])
		self.pay(invoice.reload())
		self.assertEqual(self.balances(invoice), [70])

	def test_a_sale_credited_whole_under_another_item_makes_no_card(self):
		"""The office typed « gesture » for the whole amount: nobody paid, no line names the card."""
		invoice = self.sell()
		credit = make_sales_return(invoice.name)
		credit.items[0].update({"item_code": make_other_item(), "sales_invoice_item": None})
		credit.update_outstanding_for_self = 0
		credit.insert()
		credit.submit()
		self.assertEqual(flt(invoice.reload().outstanding_amount), 0)
		self.assertEqual(self.cards(invoice), [])

	def test_a_credit_note_makes_no_card_for_a_sale_paid_before_the_shop_made_its_own(self):
		"""The old shop had made them, or they were paper: the article sent back gave the buyer a second card."""
		old_shop = frappe.get_meta("Coupon Code").has_field(sales.OLD_SHOP_SALE)
		for by_the_old_shop in (False, True)[: 1 + old_shop]:
			with self.subTest(by_the_old_shop=by_the_old_shop):
				with patch.object(sales, "get_minted_item", return_value=None):
					invoice = self.sell(other=make_other_item())
					self.pay(invoice, 100)
					if not by_the_old_shop:
						self.pay(invoice)
				if by_the_old_shop:
					donor = self.sell()
					self.pay(donor)
					theirs = {
						sales.OLD_SHOP_SALE: invoice.name,
						sales.SOLD_INVOICE: None,
						sales.SOLD_ROW: None,
					}
					frappe.db.set_value("Coupon Code", self.cards(donor)[0].name, theirs)

				for case in ({"line": 1}, {"line": 1, "rate": 0}, {"line": 0}):
					credit = self.give_back(invoice, **case)
					self.assertEqual(self.cards(invoice), [], case)
					credit.reload().cancel()
					self.assertEqual(self.cards(invoice), [], case)

	def test_a_card_is_made_beside_one_the_old_shop_still_sells(self):
		if not frappe.get_meta("Coupon Code").has_field(sales.OLD_SHOP_SALE):
			self.skipTest("the old shop never ran on this site")
		theirs = make_other_item()
		invoice = self.sell(other=theirs)
		donor = self.sell()
		self.pay(donor)
		made = {sales.OLD_SHOP_SALE: invoice.name, sales.SOLD_INVOICE: None, sales.SOLD_ROW: None}
		frappe.db.set_value("Coupon Code", self.cards(donor)[0].name, made)
		with patch.object(sales, "is_sold_by_webshop", side_effect=lambda item: item == theirs):
			self.pay(invoice)
		self.assertEqual(self.balances(invoice), [100])

	def test_a_used_card_is_not_asked_for_while_another_waits_for_its_payment(self):
		invoice = self.sell(qty=2)
		payment = self.pay(invoice)
		used, waiting = [card.name for card in self.cards(invoice)]
		payment.cancel()
		values = {ledger.BALANCE: 60, sales.VOIDED_BY: None, "used": 0}
		frappe.db.set_value("Coupon Code", used, values)
		credit = self.give_back(invoice.reload())
		self.assertEqual(frappe.db.get_value("Coupon Code", waiting, sales.VOIDED_BY), credit.name)
		self.assertEqual(self.balances(invoice), [60, 0])

	def test_a_used_card_is_not_swapped_for_a_waiting_one_of_another_value(self):
		invoice = self.sell(more=[50])
		payment = self.pay(invoice)
		used = next(card.name for card in self.cards(invoice) if flt(card.get(ledger.BALANCE)) == 100)
		payment.cancel()
		frappe.db.set_value("Coupon Code", used, {ledger.BALANCE: 60, sales.VOIDED_BY: None, "used": 0})
		with self.assertRaises(frappe.ValidationError):
			self.give_back(invoice.reload(), by_hand=True)

	def test_a_line_typed_by_hand_returns_the_card_nearest_in_value(self):
		invoice = self.sell(rate=50, more=[100])
		self.give_back(invoice, line=1, by_hand=True, rate=90)
		self.pay(invoice.reload())
		self.assertEqual(self.balances(invoice), [50])

	def test_another_item_creates_no_card(self):
		invoice = self.sell(item=make_other_item())
		self.pay(invoice)
		self.assertEqual(self.cards(invoice), [])


class TestTakingAGiftCardSaleBack(GiftCardSaleCase):
	def test_cancelling_the_sale_voids_its_unspent_cards(self):
		invoice = self.sell(qty=2)
		self.pay(invoice)
		self.cancel(invoice)
		self.assertEqual(self.balances(invoice), [0, 0])

	def test_a_spent_card_keeps_the_sale(self):
		invoice = self.sell()
		self.pay(invoice)
		ledger.spend(self.cards(invoice)[0].name, 10, "ZZ-ORDER")
		with self.assertRaisesRegex(frappe.ValidationError, "already been used"):
			self.cancel(invoice)

	def test_a_credit_note_takes_one_card_and_its_cancel_gives_it_back(self):
		invoice = self.sell(qty=2)
		self.pay(invoice)
		credit = make_sales_return(invoice.name)
		credit.items[0].qty = -1
		credit.insert()
		credit.submit()
		self.assertEqual(sorted(self.balances(invoice)), [0, 100])
		credit.cancel()
		self.assertEqual(self.balances(invoice), [100, 100])

	def test_the_amended_sale_takes_its_cards_back(self):
		invoice = self.sell()
		self.pay(invoice)
		code = self.cards(invoice)[0].coupon_code
		self.cancel(invoice)
		amendment = frappe.copy_doc(invoice)
		amendment.amended_from = invoice.name
		amendment.docstatus = 0
		amendment.insert()
		amendment.submit()
		self.pay(amendment)
		self.assertEqual([card.coupon_code for card in self.cards(amendment)], [code])
		self.assertEqual(self.balances(amendment), [100])

	def amend(self, invoice, qty, other=None):
		amendment = frappe.copy_doc(invoice)
		amendment.amended_from, amendment.docstatus = invoice.name, 0
		amendment.items[0].qty = qty
		if other:
			amendment.append("items", {"item_code": other, "qty": 1, "rate": 50})
		amendment.insert()
		amendment.submit()
		return amendment

	def test_an_amended_sale_with_fewer_cards_never_takes_the_others_over(self):
		"""Two cards sold, corrected to one card and an article: the article sent back turned the second card on."""
		invoice = self.sell(qty=2)
		self.pay(invoice)
		self.cancel(invoice)
		amendment = self.amend(invoice, qty=1, other=make_other_item())
		self.pay(amendment)
		self.assertEqual(self.balances(amendment), [100])

		self.give_back(amendment, line=1)
		self.assertEqual(self.balances(amendment), [100])
		self.give_back(amendment)
		self.assertEqual(self.balances(amendment), [0])
		self.assertEqual(self.balances(invoice), [0])

	def test_an_amended_sale_given_back_in_part_before_it_is_paid_takes_what_is_left(self):
		invoice = self.sell(qty=2)
		self.pay(invoice)
		self.cancel(invoice)
		amendment = self.amend(invoice, qty=2)
		self.give_back(amendment)
		self.pay(amendment.reload())
		self.assertEqual(self.balances(amendment), [100])
		self.assertEqual(self.balances(invoice), [0])
