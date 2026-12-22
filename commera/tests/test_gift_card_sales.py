# //// Neoffice — added file (no upstream equivalent). The shop's gift cards are created when their sale is paid.
"""Selling the gift card item of the shop: one card per unit once the invoice is paid, never before, never twice.
The sale's cancel or credit note takes the unspent cards back, and refuses once one was spent."""

import json
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_months, flt, getdate, today

from commera.commera_loyalty import ledger, sales
from commera.commera_loyalty.product import get_gift_card_offer
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_offline_payments import make_staff
from commera.tests.test_swiss_payments import ensure_bank_account

CARD_ITEM = "ZZ-SHOP-GIFT-CARD"


def offer_cards():
	"""The shop sells its gift card item."""
	if not frappe.db.exists("Item", CARD_ITEM):
		item = {"doctype": "Item", "item_code": CARD_ITEM, "item_group": "Products", "stock_uom": "Nos"}
		frappe.get_doc({**item, "is_stock_item": 0}).insert(ignore_permissions=True)
	settings = frappe.get_single("Commera Gift Card Settings")
	settings.update({"gift_card_item": CARD_ITEM, "amounts": "50,100", "valid_months": 24})
	settings.save(ignore_permissions=True)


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

	def sell(self, rate=100, qty=1, item=CARD_ITEM):
		invoice = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"company": hooks.COMPANY,
				"customer": self.customer,
				"items": [{"item_code": item, "qty": qty, "rate": rate}],
			}
		)
		invoice.insert()
		invoice.submit()
		return invoice

	def pay(self, invoice):
		entry = get_payment_entry("Sales Invoice", invoice.name, bank_account=hooks.DEFAULT_CASH_ACCOUNT)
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
		invoice = self.sell()
		allocations = [{"discount_class": "Order", "amount": 20}]
		invoice.custom_discount_allocations = json.dumps(allocations)
		self.assertEqual(sales.get_value(invoice, invoice.items[0]), 80)

	def test_another_item_creates_no_card(self):
		frappe.set_user("Administrator")
		other = {
			"doctype": "Item",
			"item_code": "ZZ-NOT-A-CARD",
			"item_group": "Products",
			"stock_uom": "Nos",
		}
		frappe.get_doc({**other, "is_stock_item": 0}).insert(
			ignore_permissions=True, ignore_if_duplicate=True
		)
		frappe.set_user(make_staff())
		invoice = self.sell(item="ZZ-NOT-A-CARD")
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
