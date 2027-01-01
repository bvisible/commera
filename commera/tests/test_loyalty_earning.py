# //// Neoffice — added file (no upstream equivalent). The points a purchase earns (commera_loyalty/earning.py).
"""The points a page announces are those the invoice credits: on the total with tax, at the level this order reaches,
and once for each franc, so a gift card earns when it is spent and not when it is bought."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return
from frappe.utils.data import add_days, flt, today

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_loyalty import buyer, earning, points
from commera.orders.credit_notes import save_credit_note
from commera.tests import test_gift_card_orders as card_orders
from commera.tests import test_gift_card_sales as card_sales
from commera.tests import test_loyalty_points as loyalty
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_cards import make_card
from commera.tests.test_market_taxes import make_tax_account
from commera.tests.test_offline_payments import make_staff

LEVELS = "ZZ Level Points"
# 1 point a franc, then 1.5, then 2: ERPNext keeps the francs of one point, with nine decimals.
RULES = (("Bronze", 1, 0), ("Silver", 0.666666667, 500), ("Gold", 0.5, 2000))


def ensure_levels() -> str:
	if not frappe.db.exists("Loyalty Program", LEVELS):
		program = frappe.copy_doc(frappe.get_doc("Loyalty Program", loyalty.ensure_program()))
		program.update({"loyalty_program_name": LEVELS, "loyalty_program_type": "Multiple Tier Program"})
		program.set("collection_rules", [])
		for tier, factor, spent in RULES:
			rule = {"tier_name": tier, "collection_factor": factor, "min_spent": spent}
			program.append("collection_rules", rule)
		program.insert(ignore_permissions=True)
	return LEVELS


class EarningCase(loyalty.PointsOrderCase):
	"""A shopper of a program with levels, and a cart of 100.-."""

	sold_without_vat = card_orders.TestGiftCardAsPayment.sold_without_vat

	def setUp(self):
		super().setUp()
		self.set_program(auto_opt_in=0, to_date=None)
		frappe.db.set_single_value(loyalty.SETTINGS, "loyalty_program", LEVELS)
		frappe.db.set_value("Customer", self.customer, "loyalty_program", LEVELS)
		card_sales.offer_cards()
		self.price(50)
		self.open_account()

	def open_account(self):
		"""The shopper's account on the shop, linked to his customer."""
		row = {"doctype": "Portal User", "parenttype": "Customer", "parentfield": "portal_users"}
		user = self.create_shopper_user(self.contact_email)
		frappe.get_doc({**row, "parent": self.customer, "user": user}).insert(ignore_permissions=True)

	def set_program(self, **values):
		frappe.db.set_value("Loyalty Program", ensure_levels(), values)
		frappe.clear_document_cache("Loyalty Program", LEVELS)

	def price(self, rate, taxes=()):
		"""A new cart of two units at `rate`."""
		frappe.db.set_value("Item Price", {"item_code": self.item_code}, "price_list_rate", rate)
		self.quotation = self.create_cart_quotation()
		self.quotation.set("taxes", list(taxes))
		self.quotation.flags.ignore_permissions = True
		self.quotation.save()

	def vat(self, included) -> dict:
		return {
			"charge_type": "On Net Total",
			"account_head": make_tax_account(hooks.COMPANY),
			"rate": 8.1,
			"description": "VAT 8.1%",
			"included_in_print_rate": included,
		}

	def spend_before(self, amount):
		"""Bought earlier, as ERPNext keeps it."""
		entry = {
			"doctype": "Loyalty Point Entry",
			"loyalty_program": LEVELS,
			"customer": self.customer,
			"loyalty_points": amount,
			"purchase_amount": amount,
			"invoice_type": "Sales Invoice",
			"expiry_date": add_days(today(), 365),
			"posting_date": today(),
			"company": hooks.COMPANY,
		}
		frappe.get_doc(entry).insert(ignore_permissions=True)

	def fill(self, used=0, card=None):
		frappe.set_user(make_staff())
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.update({points.USED: used, "custom_gift_card": card and card.name})
		quotation.save()
		frappe.set_user("Administrator")
		self.quotation = quotation
		return quotation

	def announced(self) -> int:
		return (self.state().get("earn") or {}).get("points", 0)

	def state(self) -> dict:
		"""The cart as the shopper reads it."""
		frappe.set_user(self.contact_email)
		state = buyer.get_cart_state(frappe._dict(user=self.contact_email), self.quotation) or {}
		frappe.set_user("Administrator")
		return state

	def line(self, price, item_code=None, **theme):
		"""The words under a price, as they are read once for a list."""
		frappe.local.request_cache.clear()
		return buyer.get_points_line(price, item_code, frappe._dict(theme) if theme else None)

	def buy(self):
		"""Paid at the gateway, or by a card that covers it all: the order is invoiced at once."""
		due = flt(self.quotation.rounded_total or self.quotation.grand_total)
		payment = (loyalty.GATEWAY, due, "ZZ-REF") if due else ("Gift Card", None, None)
		frappe.set_user("Guest")
		order = loyalty.place_order(self.quotation, *payment)
		frappe.set_user("Administrator")
		filters = {"sales_order": order.name, "docstatus": 1}
		return frappe.get_doc("Sales Invoice", frappe.db.get_value("Sales Invoice Item", filters, "parent"))

	def bill(self, *rows, taxes=()):
		"""An invoice of the desk, each row an item and its price."""
		frappe.set_user(make_staff())
		values = {"doctype": "Sales Invoice", "company": hooks.COMPANY, "customer": self.customer}
		items = [{"item_code": item, "qty": 1, "rate": rate} for item, rate in rows]
		invoice = frappe.get_doc({**values, "items": items, "taxes": list(taxes)})
		invoice.insert()
		invoice.submit()
		frappe.set_user("Administrator")
		return invoice

	def give_back_one(self, invoice):
		frappe.set_user(make_staff())
		note = make_sales_return(invoice.name)
		note.items[0].qty = -1
		note.insert()
		note.submit()
		frappe.set_user("Administrator")
		return note

	def credited(self, invoice) -> int:
		filters = {"invoice": invoice.name, "redeem_against": ["is", "not set"]}
		return sum(frappe.get_all("Loyalty Point Entry", filters=filters, pluck="loyalty_points"))

	def spent(self) -> float:
		details = earning.get_loyalty_details(self.customer, LEVELS, company=hooks.COMPANY)
		return flt(details["total_spent"], 2)

	def sold_card(self, amount):
		"""A gift card the shop sold, which pays as a discount: its sale paid its VAT."""
		card = make_card(amount)
		sale = self.bill((card_sales.CARD_ITEM, amount))
		frappe.db.set_value("Coupon Code", card.name, "custom_commera_invoice", sale.name)
		return card

	def assert_earns(self, expected):
		self.assertEqual(self.announced(), expected)
		self.assertEqual(self.credited(self.buy()), expected)


class TestTheLevelOfTheBuyer(EarningCase):
	def test_the_first_level_earns_one_point_a_franc(self):
		self.assert_earns(100)

	def test_one_and_a_half_point_a_franc_is_150_points_for_100_francs(self):
		self.spend_before(600)
		self.assert_earns(150)

	def test_the_order_that_reaches_a_level_earns_at_its_rate(self):
		self.spend_before(400)
		self.assert_earns(150)

	def test_the_order_just_below_a_level_keeps_the_rate_before(self):
		self.spend_before(399.99)
		self.assert_earns(100)

	def test_the_highest_level_earns_the_most(self):
		self.spend_before(5000)
		self.assert_earns(200)

	def test_the_customer_carries_the_level_reached(self):
		self.spend_before(400)
		self.buy()
		self.assertEqual(frappe.db.get_value("Customer", self.customer, "loyalty_program_tier"), "Silver")

	def test_an_order_that_waits_for_its_invoice_is_not_spent_yet(self):
		self.spend_before(400)
		self.place(100, COD_PAYMENT_MODE)
		self.assertEqual(self.spent(), 400)


class TestTheAmountThatEarns(EarningCase):
	def test_the_tax_added_to_the_price_earns_too(self):
		self.price(50, [self.vat(included=0)])
		self.assert_earns(108)

	def test_the_tax_inside_the_price_is_not_taken_off(self):
		self.price(50, [self.vat(included=1)])
		self.assert_earns(100)

	def test_the_francs_paid_with_points_earn_nothing(self):
		self.spend_before(400)
		self.fill(used=200)
		self.assert_earns(90)

	def test_a_unit_given_back_takes_its_points_with_it(self):
		self.spend_before(600)
		invoice = self.buy()
		self.give_back_one(invoice)
		self.assertEqual(self.credited(invoice), 75)
		self.assertEqual(self.spent(), 650)

	def test_points_somebody_gave_on_an_invoice_stay_as_they_are(self):
		invoice = self.buy()
		given = frappe.copy_doc(frappe.get_doc("Loyalty Point Entry", {"invoice": invoice.name}))
		given.update({"loyalty_points": 250, "purchase_amount": 100})
		given.insert(ignore_permissions=True)
		self.assertEqual((given.loyalty_points, given.purchase_amount), (250, 100))

	def test_whole_points_are_counted_as_the_books_do(self):
		for amount, factor, expected in (
			(100, 0.666666667, 150),
			(99.99, 1, 99),
			(14999.99, 100, 149),
			(100, 0.333333333, 300),
			(0, 1, 0),
			(-5, 1, 0),
		):
			with self.subTest(amount=amount, factor=factor):
				self.assertEqual(earning.count_points(amount, factor), expected)


class TestAGiftCardEarnsOnce(EarningCase):
	@classmethod
	def setUpClass(cls):
		card_orders.TestGiftCardAsPayment.ensure_origin_fields()  # a column commits
		super().setUpClass()

	def test_buying_a_gift_card_earns_nothing(self):
		invoice = self.bill((card_sales.CARD_ITEM, 100))
		self.assertEqual((self.credited(invoice), self.spent()), (0, 0))

	def test_a_product_bought_with_a_gift_card_earns_alone(self):
		rows = ((card_sales.CARD_ITEM, 100), (self.item_code, 100))
		invoice = self.bill(*rows, taxes=[self.vat(included=0)])
		self.assertEqual((self.credited(invoice), self.spent()), (108, 108.1))

	def test_the_card_the_shop_sold_earns_when_it_pays(self):
		self.fill(card=self.sold_card(30))
		self.assertEqual(flt(self.quotation.grand_total), 70)
		self.assert_earns(100)

	def test_the_card_that_pays_it_all_earns_too(self):
		self.fill(card=self.sold_card(150))
		self.assert_earns(100)

	def test_a_card_sold_without_vat_earns_when_it_pays(self):
		self.fill(card=self.sold_without_vat(30))
		self.assert_earns(100)

	def test_a_card_offered_is_a_discount_and_earns_nothing(self):
		self.fill(card=make_card(30))
		self.assert_earns(70)

	def test_a_card_whose_sale_earned_already_earns_nothing_more(self):
		"""Sold before the shop took the cards out of the count."""
		card = self.sold_card(30)
		sale = frappe.db.get_value("Coupon Code", card.name, "custom_commera_invoice")
		frappe.db.set_value("Loyalty Point Entry", {"invoice": sale}, "purchase_amount", 30)
		self.fill(card=card)
		self.assert_earns(70)

	def test_the_card_the_till_takes_earns_too(self):
		card = self.sold_card(30)
		sale = {"items": [{"item_code": self.item_code}], "discount_amount": 30}
		for field in ("coupon_code", "posa_coupon_code"):
			with self.subTest(field=field):
				invoice = frappe.get_doc({"doctype": "Sales Invoice", **sale})
				invoice.set(field, card.name)
				self.assertEqual(earning.get_card_part(invoice, earning.get_card_orders(invoice)), 30)

	def test_the_delivery_a_card_pays_earns_with_the_goods(self):
		"""The discount is worth more than the goods: their lines are below zero."""
		lines = [(card_sales.CARD_ITEM, 100, -5), (self.item_code, 100, -5)]
		items = [{"item_code": code, "amount": price, "net_amount": net} for code, price, net in lines]
		order = frappe.get_doc({"doctype": "Sales Order", "items": items, "discount_amount": 210})
		self.assertEqual(earning.count_sale(order, total=0, by_card=210), 110)

	def test_no_centime_is_lost_beside_a_card_with_tax(self):
		rows = ((card_sales.CARD_ITEM, 145), (self.item_code, 100))
		self.assertEqual(self.credited(self.bill(*rows, taxes=[self.vat(included=1)])), 100)

	def test_a_unit_given_back_takes_the_points_the_card_earned(self):
		self.fill(card=self.sold_card(30))
		invoice = self.buy()
		self.give_back_one(invoice)
		self.assertEqual(self.credited(invoice), 50)

	def test_everything_given_back_leaves_no_point_whatever_the_card_paid(self):
		"""neoffice_theme left the part of the card: 30 of 100."""
		for amount in (30, 150):
			with self.subTest(amount=amount):
				self.quotation = self.create_cart_quotation()
				self.fill(card=self.sold_card(amount))
				invoice = self.buy()
				for left in (50, 0):
					save_credit_note(invoice.name, {row.so_detail: 1 for row in invoice.items})
					self.assertEqual(self.credited(invoice), left)

	def test_gift_cards_given_back_one_by_one_earn_nothing(self):
		"""neoffice_theme gave the last one points its sale never had."""
		invoice = self.bill(*[(card_sales.CARD_ITEM, 50)] * 3)
		for row in invoice.items[:2]:
			frappe.set_user(make_staff())
			note = make_sales_return(invoice.name)
			note.items = [line for line in note.items if line.sales_invoice_item == row.name]
			note.insert()
			note.submit()
			frappe.set_user("Administrator")
			self.assertEqual(self.credited(invoice), 0)

	def test_what_neoffice_theme_asks_for(self):
		"""(what counts in the sale, what came back of it): the card that paid is in both, the card sold in none."""
		self.assertIn(
			"commera.commera_loyalty.earning.count_for_points", frappe.get_hooks("neoffice_count_for_points")
		)
		self.fill(card=self.sold_card(30))
		invoice = self.buy()
		self.assertEqual(earning.count_for_points(invoice, []), (100, 0))
		note = save_credit_note(invoice.name, {row.so_detail: 1 for row in invoice.items})
		self.assertEqual(flt(note.grand_total), -35)
		self.assertEqual(earning.count_for_points(invoice, [note.name]), (100, 50))
		sells_one = self.bill((card_sales.CARD_ITEM, 100), (self.item_code, 100))
		self.assertEqual(earning.count_for_points(sells_one, []), (100, 0))

	def test_a_card_whose_sale_was_partly_given_back_earned_with_it(self):
		"""The return lowers the money of the line: what the sale counted is kept beside."""
		sale = self.bill((card_sales.CARD_ITEM, 50))
		counted = {"purchase_amount": 0, earning.AT_SALE: 50}
		if not frappe.get_meta("Loyalty Point Entry").has_field(earning.AT_SALE):
			self.skipTest("neoffice_theme keeps it")
		frappe.db.set_value("Loyalty Point Entry", {"invoice": sale.name}, counted)
		self.assertTrue(earning.has_earned(sale.name))

	def test_a_card_that_comes_back_with_the_delivery(self):
		card = {"item_code": card_sales.CARD_ITEM, "amount": -50, "net_amount": -50}
		note = frappe.get_doc({"doctype": "Sales Invoice", "is_return": 1, "items": [card]})
		self.assertEqual(earning.count_sale(note, total=60, by_card=0), 10)


class TestWhoEarns(EarningCase):
	def leave_the_program(self):
		frappe.db.set_value("Customer", self.customer, "loyalty_program", None)
		frappe.clear_document_cache("Customer", self.customer)

	def test_a_buyer_without_a_program_is_put_in_the_shops_own_and_credited(self):
		self.leave_the_program()
		self.set_program(auto_opt_in=1)
		self.assert_earns(100)
		self.assertEqual(frappe.db.get_value("Customer", self.customer, "loyalty_program"), LEVELS)

	def test_a_program_that_takes_nobody_in_by_itself_promises_nothing(self):
		self.leave_the_program()
		self.assert_earns(0)

	def test_a_buyer_the_program_leaves_out_is_promised_nothing_and_stays_out(self):
		"""His invoice credits him nothing."""
		self.leave_the_program()
		self.set_program(auto_opt_in=1)
		with patch.object(earning, "is_banned", return_value=True, create=True):
			self.assert_earns(0)
		self.assertFalse(frappe.db.get_value("Customer", self.customer, "loyalty_program"))

	def test_who_a_program_leaves_out(self):
		row = frappe._dict(doctype="Loyalty Program Banned Customer", customer=self.customer)
		program = frappe._dict(get_all_children=lambda: [row])
		self.assertTrue(earning.is_banned(self.customer, program))
		self.assertFalse(earning.is_banned("ZZ Somebody Else", program))
		self.assertFalse(earning.is_banned(None, program))

	def test_a_program_that_ended_promises_nothing(self):
		self.set_program(to_date=add_days(today(), -1))
		self.assert_earns(0)

	def test_a_shop_that_offers_no_points_says_nothing(self):
		frappe.db.set_single_value(loyalty.SETTINGS, "enabled", 0)
		self.assertEqual(self.announced(), 0)

	def test_a_visitor_sees_the_first_level_when_the_shop_says_so(self):
		self.set_program(auto_opt_in=1)
		frappe.set_user("Guest")
		self.assertIsNone(self.line(100))
		frappe.set_user("Administrator")
		frappe.db.set_single_value(loyalty.SETTINGS, "show_to_guests", 1)
		frappe.set_user("Guest")
		self.assertEqual(self.line(100), "Earn 100 points")


class TestTheProductPage(EarningCase):
	def setUp(self):
		super().setUp()
		self.set_program(auto_opt_in=1)
		self.enterContext(patch.object(earning, "get_tax_rate", return_value=8.1, create=True))

	def estimate(self, item_code, included):
		context = {"prices_include_tax": included}
		with patch.object(earning, "get_store_tax_context", return_value=context, create=True):
			return self.line(100, item_code)

	def test_a_price_shown_before_tax_earns_on_what_is_paid(self):
		self.assertEqual(self.estimate(self.item_code, included=False), "Earn 108 points")

	def test_a_price_shown_with_tax_earns_on_itself(self):
		self.assertEqual(self.estimate(self.item_code, included=True), "Earn 100 points")

	def test_the_page_of_the_gift_card_promises_nothing(self):
		self.assertIsNone(self.estimate(card_sales.CARD_ITEM, included=True))
