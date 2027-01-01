# //// Neoffice — added file (no upstream equivalent). Prices without their VAT, and a discount on the whole of the sale.
"""What staff or a rule of the ERP gives on the total is read as the invoice says it: before the VAT, which is then the one
after the discount. The ERP counts that discount with its VAT: 97.29 off 972.90 is 90.00 off 900.00."""

import frappe
from frappe.utils.data import flt

from commera.api.admin.orders import get_order
from commera.checkout.summary import get_charge_summary
from commera.discounts.allocations import get_order_discount_rows
from commera.emails.notifications import get_order_totals
from commera.orders.print_views import get_invoice_document
from commera.orders.return_requests import get_unit_refunds
from commera.platform.compat import make_sales_invoice
from commera.sdk import orders as sdk_orders
from commera.tests import test_discount_between_documents as between
from commera.tests.test_discount_codes import as_role
from commera.tests.test_gift_cards import make_card


class TestADiscountBesideAnAddedTax(between.PackagesCase):
	make_tax = between.TestACodeBesideADiscountBeforeTax.make_tax

	def setUp(self):
		super().setUp()
		self.company = frappe.db.get_single_value("Commera Settings", "company")
		self.vat = {**self.make_tax("On Net Total", 8.1), "included_in_print_rate": 0}

	def fill(self, lines=None, codes=(), vat=None, **on_the_sale):
		with as_role("sales_manager"):
			cart = self.create_quotation(lines or {self.shirt: 10}, codes, taxes=(vat or self.vat,))
			cart.update({"apply_discount_on": "Grand Total", **on_the_sale})
			cart.save()
		return cart

	def read_letter(self, letter):
		"""What the e-mail writes between the goods and the total, but the rounding of a currency without its cents."""
		return [
			row["amount"] for row in letter["discounts"] + letter["charges"] if row.get("label") != "Rounding"
		]

	def assert_reads(self, summary, discounts, tax, total):
		self.assertEqual([row["amount"] for row in summary["discounts"]], discounts)
		self.assertEqual([row["amount"] for row in summary["taxes"]], [tax])
		self.assertEqual(summary["subtotal"], 900)
		self.assertAlmostEqual(900 - sum(discounts) + tax, total, places=2)

	def test_the_cart_says_it_before_the_tax_and_the_tax_after_it(self):
		cart = self.fill(additional_discount_percentage=10)
		self.assertEqual((cart.discount_amount, cart.net_total, cart.grand_total), (97.29, 810, 875.61))

		summary = get_charge_summary(cart)

		self.assert_reads(summary, [90], 65.61, cart.grand_total)
		self.assertEqual(summary["discount_amount"], 90)
		self.assertEqual(summary["tax_summary"]["added"]["total"], 65.61)

	def test_every_page_of_its_order_says_the_same(self):
		with as_role("sales_manager"):
			order = self.place_order(self.fill(additional_discount_percentage=10))
			order.submit()
			merchant, shared = get_order(order.name), sdk_orders.get_order(order.name)
		letter = get_order_totals(order, [{"amount": 900}], order.grand_total)

		self.assertEqual([row["amount"] for row in get_order_discount_rows(order)], [90])
		self.assertEqual([row["amount"] for row in shared["taxes"]], [65.61])
		self.assertEqual(
			([row["amount"] for row in merchant["order_discounts"]], merchant["tax"]), ([90], 65.61)
		)
		self.assertEqual(self.read_letter(letter), [90, 65.61])
		self.assertEqual(
			shared["order_discounts"],
			[{"title": None, "amount": 90, "discount_class": "Order"}],
		)

	def test_its_invoice_adds_up(self):
		with as_role("sales_manager"):
			order = self.place_order(self.fill(additional_discount_percentage=10))
			order.submit()
		with as_role("accountant"):
			invoice = make_sales_invoice(order.name)
			invoice.insert()

		printed = get_invoice_document(invoice)

		read = [row["amount"] for row in printed["discounts"] + printed["taxes"]]
		self.assertEqual((printed["subtotal"], read), (900, [90, 65.61]))

	def test_a_code_beside_it_is_said_the_same_way(self):
		"""20 off the total with its VAT is 18.50 before it. What staff type holds the code: 97.29 of theirs, and its 20."""
		cart = self.fill(codes=(self.create_code(amount=20),), discount_amount=117.29)

		self.assert_reads(get_charge_summary(cart), [18.5, 90], 64.11, cart.grand_total)

	def test_a_code_alone_says_its_own_sum(self):
		cart = self.fill(codes=(self.create_code(amount=20),))

		self.assert_reads(get_charge_summary(cart), [20], 71.28, cart.grand_total)

	def test_a_gift_card_says_the_whole_sum_it_pays(self):
		"""It pays the VAT with the goods: the VAT read is the one before it."""
		cart = self.fill(additional_discount_percentage=10, custom_gift_card=make_card(50).name)
		self.assertEqual((cart.custom_gift_card_amount, cart.grand_total), (50, 825.61))

		self.assert_reads(get_charge_summary(cart), [90, 50], 65.61, cart.grand_total)
		with as_role("sales_manager"):
			order = self.place_order(cart)
			merchant = get_order(order.name)
		letter = get_order_totals(order, [{"amount": 900}], order.grand_total)
		self.assertEqual(
			([row["amount"] for row in merchant["order_discounts"]], merchant["tax"]), ([90, 50], 65.61)
		)
		self.assertEqual(self.read_letter(letter), [90, 50, 65.61])

	def test_prices_with_their_tax_are_read_as_before(self):
		cart = self.fill(vat={**self.vat, "included_in_print_rate": 1}, additional_discount_percentage=10)

		summary = get_charge_summary(cart)

		self.assertEqual((summary["subtotal"], summary["discount_amount"], summary["total"]), (900, 90, 810))
		self.assertEqual([row["amount"] for row in summary["discounts"]], [90])
		self.assertEqual([row["amount"] for row in summary["taxes"]], [60.69])

	def test_an_article_sent_back_is_worth_what_was_paid_for_it(self):
		"""Two rates in one order: the discount, counted with its VAT, was shared by the prices without it."""
		reduced = {"doctype": "Item Tax Template", "title": self.vat["account_head"], "company": self.company}
		reduced["taxes"] = [{"tax_type": self.vat["account_head"], "tax_rate": 2.6}]
		template = frappe.get_doc(reduced).insert(ignore_permissions=True).name
		cart = self.fill({self.shirt: 5, self.cap: 5})
		with as_role("sales_manager"):
			self.get_line(cart, self.cap).item_tax_template = template
			cart.additional_discount_percentage = 10
			cart.save()
			order = self.place_order(cart)

		worth = get_unit_refunds(order)

		paid = {self.shirt: 90 * 0.9 * 1.081, self.cap: 40 * 0.9 * 1.026}
		for row in order.items:
			self.assertAlmostEqual(worth[row.name], paid[row.item_code], delta=0.01)
		self.assertAlmostEqual(sum(5 * flt(each) for each in worth.values()), order.grand_total, delta=0.02)
