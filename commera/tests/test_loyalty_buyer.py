# //// Neoffice — added file (no upstream equivalent). What the shop tells a buyer about the points (commera_loyalty/buyer.py).
"""The level and the way that is left, in the cart, after an order and in the account: read from ERPNext's own levels and
entries, told to the signed-in buyer alone."""

import unittest
from unittest.mock import patch

import frappe
from frappe.utils.data import add_days, flt, today

from commera import sdk
from commera.checkout import totals
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b import method_rules
from commera.commera_loyalty import buyer, earning, levels, points
from commera.localization.market_prices import MarketPrices
from commera.patches import show_points_on_cards
from commera.sdk import account, catalog
from commera.shop_themes.render import render_themed_template
from commera.storefront.cache import is_domain_dirty
from commera.tests import test_gift_card_orders as card_orders
from commera.tests import test_gift_card_sales as card_sales
from commera.tests import test_loyalty_points as loyalty
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_loyalty_earning import LEVELS, EarningCase

THEME = {"show_points": 1}


def answered(**made_up):
	"""neoffice_theme's answer to the hook, which a site without it does not have."""
	return patch.object(points, "read_make_up", return_value=made_up)


def program_of(*steps):
	rules = [
		frappe._dict(tier_name=f"L{index}", collection_factor=1, min_spent=step)
		for index, step in enumerate(steps)
	]
	return frappe._dict(collection_rules=rules)


class TestTheGauge(unittest.TestCase):
	def test_every_level_is_as_long_as_the_next_and_filled_in_proportion(self):
		steps = [0, 500, 1500]
		for spent, share in (
			(0, 0),
			(250, 25),
			(500, 50),
			(1000, 75),
			(1499.99, 100),
			(1500, 100),
			(9000, 100),
		):
			with self.subTest(spent=spent):
				self.assertAlmostEqual(levels.get_share(steps, spent), share, places=1)

	def test_gold_is_the_top_of_a_short_program_and_finer_metals_come_above_it(self):
		self.assertEqual(levels.get_metals(2), [levels.SILVER, levels.GOLD])
		self.assertEqual(levels.get_metals(3), [levels.BRONZE, levels.SILVER, levels.GOLD])
		self.assertEqual(levels.get_metals(7)[-3:], [levels.DIAMOND] * 3)

	def test_a_program_of_one_level_has_no_gauge(self):
		self.assertIsNone(levels.get_standing(program_of(0), 100))

	def test_the_levels_are_placed_in_the_order_of_their_sums(self):
		standing = levels.get_standing(program_of(1500, 0, 500), 600)
		self.assertEqual([level["reached"] for level in standing["levels"]], [True, True, False])
		self.assertEqual((standing["name"], standing["next"]), ("L2", "L0"))

	def test_a_rate_is_said_for_one_franc_or_for_one_point(self):
		for factor, spent, earned in (
			(0.666666667, "1.00", "1.5 points"),
			(10, "10.00", "1 point"),
			(0.5, "1.00", "2 points"),
		):
			with self.subTest(factor=factor):
				rate = levels.get_rate(frappe._dict(collection_factor=factor))
				self.assertIn(spent, rate["spent"])
				self.assertEqual(rate["points"], earned)


class TestTheCart(EarningCase):
	def standing(self):
		return self.state()["standing"]

	def test_the_cart_says_the_level_and_what_is_left_after_it(self):
		self.spend_before(600)
		standing = self.standing()
		self.assertEqual((standing["name"], standing["next"], standing["reaches"]), ("Silver", "Gold", None))
		self.assertIn("1,300.00", standing["left"].replace("\u2019", ",").replace("'", ","))
		self.assertGreater(standing["share_after"], standing["share"])

	def test_the_cart_that_reaches_a_level_says_so(self):
		self.spend_before(400)
		standing = self.standing()
		self.assertEqual(
			(standing["name"], standing["reaches"], standing["next"]), ("Bronze", "Silver", "Gold")
		)

	def test_what_is_left_of_the_balance_is_said(self):
		self.spend_before(400)
		self.fill(used=200)
		self.assertEqual(self.state()["left_text"], "200 points")

	def test_a_visitor_never_reads_what_the_customer_of_an_address_spent(self):
		frappe.db.set_single_value(loyalty.SETTINGS, "show_to_guests", 1)
		self.set_program(auto_opt_in=1)
		self.spend_before(600)
		self.assertEqual(self.announced(), 150)
		frappe.set_user("Guest")
		state = buyer.get_earned_state(self.quotation)
		frappe.set_user("Administrator")
		self.assertEqual(state["earn"]["points"], 100, "the count itself says that the address bought before")
		self.assertIsNone(state["standing"])


class TestTheCheckout(EarningCase):
	def summary(self) -> dict:
		frappe.set_user(self.contact_email)
		try:
			return totals.get_priced_checkout_summary(self.quotation)
		finally:
			frappe.set_user("Administrator")

	def assert_counts_its_total(self, shown):
		self.assertEqual(shown["loyalty"]["earn"]["points"], int(flt(shown["total"], 2)))

	def deliver(self, amount):
		account = self.vat(0)["account_head"]
		return {"charge_type": "Actual", "account_head": account, "tax_amount": amount, "description": "Post"}

	def test_the_delivery_is_counted_as_the_invoice_will(self):
		self.price(50, [self.deliver(9)])
		summary = self.summary()
		self.assertEqual(summary["total"], 109)
		self.assert_counts_its_total(summary)

	def test_the_fee_of_paying_at_the_door_is_counted_there_alone(self):
		with patch.object(totals, "get_cod_charge", return_value=9):
			summary = self.summary()
		self.assertEqual(summary["cash_on_delivery"]["total"], summary["total"] + 9)
		self.assert_counts_its_total(summary)
		self.assert_counts_its_total(summary["cash_on_delivery"])

	def test_the_surcharge_of_a_method_is_counted_with_it_alone(self):
		def add_fee(doc, _method):
			doc.append("taxes", {**self.deliver(4), "is_payment_fee": 1})
			doc.calculate_taxes_and_totals()
			return True

		with (
			patch.object(method_rules, "get_available_payment_modes", return_value=["ZZ Card"]),
			patch.object(method_rules, "get_fee_percent", return_value=4),
			patch.object(method_rules, "apply_method_fee", side_effect=add_fee),
		):
			summary = self.summary()
		method = summary["method_fees"]["ZZ Card"]
		self.assertEqual(method["total"], summary["total"] + 4)
		self.assert_counts_its_total(summary)
		self.assert_counts_its_total(method)

	def test_the_points_taken_are_those_of_the_order_not_of_the_cart(self):
		self.spend_before(2500)  # 125.- of points, for goods of 100.-
		self.price(50, [self.deliver(9)])
		self.fill(used=2500)
		state = self.summary()["loyalty"]
		self.assertEqual((state["used"], state["used_value"]), (2180, 109))
		self.assertEqual(state["left_text"], "320 points")


class TestTheCards(EarningCase):
	def test_a_card_says_what_one_unit_earns_where_the_theme_shows_it(self):
		self.set_program(auto_opt_in=1)
		self.assertEqual(self.line(24, show_points=1), "Earn 24 points")
		self.assertIsNone(self.line(24, show_points=0))

	def card(self, item_code) -> dict:
		"""A product as a list draws it: `name` is its page, never an item."""
		blank = dict.fromkeys(("brand", "item_group", "attribute_value", "image", "hover_image", "modified"))
		shown = {"name": "ZZ Page - Red", "route": "zz-page", "title": "ZZ Page", "default_price": None}
		counts = {"effective_price": 24, "has_discount": 0, "average_rating": 0, "review_count": 0}
		card = {**blank, **shown, **counts, "sizes": [{"item_code": item_code}]}
		return catalog.get_product_card(card, {}, {item_code}, MarketPrices.current(), {})

	def draw(self, item_code) -> str:
		macro = '{% from "components/macros/product_card.html" import product_card with context %}'
		theme = frappe._dict(card_image_fit="Crop", card_image_ratio="Square", **THEME)
		context = {"product": self.card(item_code), "theme": theme, "commera": sdk}
		return render_themed_template(macro + "{{ product_card(product) }}", context)

	def test_a_list_reads_the_item_of_a_card_not_the_name_of_its_page(self):
		self.set_program(auto_opt_in=1)
		self.assertIn("Earn 24 points", self.draw(self.item_code))
		frappe.local.request_cache.clear()
		self.assertNotIn("points", self.draw(card_sales.CARD_ITEM))

	def test_a_name_that_is_no_item_breaks_no_list_of_a_shop_before_tax(self):
		self.set_program(auto_opt_in=1)
		with patch.object(earning, "get_store_tax_context", return_value={"prices_include_tax": 0}):
			self.assertTrue(self.line(24, "not an item", show_points=1))

	def test_the_shop_writes_its_own_words(self):
		self.set_program(auto_opt_in=1)
		self.assertEqual(
			self.line(24, show_points=1, points_text="{points} stars for you"), "24 stars for you"
		)

	def test_a_page_says_the_points_of_each_size_and_one_line_where_they_are_the_same(self):
		self.set_program(auto_opt_in=1)
		for prices, expected in (
			((24, 60), [("small", "Earn 24 points"), ("large", "Earn 60 points")]),
			((24, 24), [(None, "Earn 24 points")]),
			((24, None), [("small", "Earn 24 points")]),
			((None, None), []),
		):
			with self.subTest(prices=prices):
				sizes = [
					{"id": code, "price": price}
					for code, price in zip(("small", "large"), prices, strict=True)
				]
				frappe.local.request_cache.clear()
				lines = buyer.get_points_lines({"variants": sizes}, frappe._dict(THEME))
				self.assertEqual(lines, expected)
		lines = buyer.get_points_lines({"id": "alone", "price": 24, "variants": []}, frappe._dict(THEME))
		self.assertEqual(lines, [(None, "Earn 24 points")])

	def test_a_price_that_is_not_shown_says_nothing(self):
		self.set_program(auto_opt_in=1)
		self.assertIsNone(self.line(None, show_points=1))

	def test_a_site_that_saved_its_theme_before_shows_them_and_one_that_switched_them_off_does_not(self):
		theme = show_points_on_cards.SETTINGS
		for stored, expected in ((None, 1), (0, 0)):
			with self.subTest(stored=stored):
				frappe.db.delete("Singles", {"doctype": theme, "field": "show_points"})
				if stored is not None:
					frappe.db.set_single_value(theme, "show_points", stored)
				show_points_on_cards.execute()
				frappe.clear_document_cache(theme, theme)
				self.assertEqual(int(frappe.db.get_single_value(theme, "show_points")), expected)


class TestTheOrder(EarningCase):
	def read(self, order, user=None):
		frappe.set_user(user or self.contact_email)
		try:
			return account.get_order(order, None)["loyalty"]
		finally:
			frappe.set_user("Administrator")

	def ordered(self):
		return self.buy().items[0].sales_order

	def test_a_paid_order_says_the_points_it_gave_and_the_balance(self):
		self.spend_before(600)
		loyalty_of = self.read(self.ordered())
		self.assertEqual(
			(loyalty_of["points"], loyalty_of["credited"], loyalty_of["balance"]), (150, True, "750 points")
		)
		self.assertFalse(loyalty_of["standing"]["moved_up"])

	def test_the_order_that_brings_a_level_celebrates_it_until_the_next_one(self):
		self.spend_before(400)
		order = self.ordered()
		self.assertTrue(self.read(order)["standing"]["moved_up"])
		self.spend_before(50)
		self.assertFalse(self.read(order)["standing"]["moved_up"])

	def test_an_order_that_waits_for_its_invoice_says_the_points_to_come(self):
		self.place(100, COD_PAYMENT_MODE)
		order = frappe.db.get_value("Sales Order", {"customer": self.customer}, order_by="creation desc")
		loyalty_of = self.read(order)
		self.assertFalse(loyalty_of["credited"])
		self.assertGreater(loyalty_of["points"], 0)
		self.assertIsNone(loyalty_of["made_up"])
		for left, said in ((1, "1 of them will"), (9999, f"{loyalty_of['points']} of them will")):
			with self.subTest(left=left), answered(left=left, made=0):
				self.assertIn(said, self.read(order)["made_up"])

	def test_the_order_says_what_the_points_took_off_its_total(self):
		self.spend_before(300)
		self.place(200, COD_PAYMENT_MODE)
		order = frappe.db.get_value("Sales Order", {"customer": self.customer}, order_by="creation desc")
		frappe.set_user(self.contact_email)
		read = account.get_order(order, None)
		frappe.set_user("Administrator")
		(row,) = read["deductions"]
		worth = flt(frappe.db.get_value("Sales Order", order, "custom_loyalty_amount"))
		self.assertGreater(worth, 0)
		self.assertEqual((row["kind"], flt(row["amount"])), ("points", worth))

	def test_the_order_says_which_of_its_points_make_up_for_those_of_a_return(self):
		order = self.ordered()
		self.assertIsNone(self.read(order)["made_up"])
		with answered(left=0, made=60) as asked:
			self.assertIn("60 of them", self.read(order)["made_up"])
		(customer, _program, company, entries) = asked.call_args.args
		self.assertEqual((customer, company, len(entries)), (self.customer, hooks.COMPANY, 1))

	def test_a_shop_without_points_says_nothing(self):
		order = self.ordered()
		frappe.db.set_single_value(loyalty.SETTINGS, "enabled", 0)
		self.assertIsNone(self.read(order))


class TestTheAccount(EarningCase):
	def page(self, **options):
		frappe.set_user(self.contact_email)
		page = buyer.get_points_page(**options)
		frappe.set_user("Administrator")
		return page

	def give(self, count, days, **values):
		entry = {
			"doctype": "Loyalty Point Entry",
			"loyalty_program": LEVELS,
			"customer": self.customer,
			"loyalty_points": count,
			"purchase_amount": 0,
			"invoice_type": "Sales Invoice",
			"expiry_date": add_days(today(), days),
			"posting_date": today(),
			"company": hooks.COMPANY,
		}
		return frappe.get_doc({**entry, **values}).insert(ignore_permissions=True)

	def test_the_page_says_the_next_points_to_expire_less_those_already_spent(self):
		first = self.give(100, 10)
		self.give(300, 40)
		self.give(-20, 10, redeem_against=first.name)
		self.assertEqual(self.page()["expiring"]["text"], "80 points")

	def test_the_page_says_the_points_still_to_make_up_for(self):
		self.give(100, 10)
		self.assertIsNone(self.page()["to_make_up"])
		for left, said in ((30, "next 30 points"), (1, "next point")):
			with self.subTest(left=left), answered(left=left, made=0):
				self.assertIn(said, self.page()["to_make_up"])

	def test_points_that_never_expire_are_not_announced(self):
		self.give(100, 0, expiry_date=buyer.NEVER)
		self.assertIsNone(self.page()["expiring"])

	def test_the_moves_are_said_by_order_and_an_order_paid_from_two_purchases_is_one_line(self):
		first, second = self.give(60, 10), self.give(300, 40)
		invoice = self.buy()
		order = invoice.items[0].sales_order
		for source, count in ((first, -60), (second, -40)):
			self.give(
				count, 10, redeem_against=source.name, invoice_type="Sales Invoice", invoice=invoice.name
			)
		moves = self.page()["moves"]
		spent = [move for move in moves if move["label"] == f"Used on {order}"]
		self.assertEqual([(move["points"], bool(move["value"])) for move in spent], [("\u2212100", True)])
		self.assertIn(("Adjustment", "+300"), [(move["label"], move["points"]) for move in moves])
		self.assertIn((f"Order {order}", "+100"), [(move["label"], move["points"]) for move in moves])

	def test_points_given_by_hand_stand_beside_those_of_an_order(self):
		self.spend_before(900)  # no invoice, and yet its kind is that of one
		order = self.buy().items[0].sales_order
		self.assertEqual({move["label"] for move in self.page()["moves"]}, {f"Order {order}", "Adjustment"})

	def test_the_page_starts_with_a_few_moves_and_can_show_them_all(self):
		for _index in range(buyer.MOVES + 2):
			self.give(10, 40)
		self.assertEqual((len(self.page()["moves"]), self.page()["has_more"]), (buyer.MOVES, True))
		self.assertEqual(
			(len(self.page(show_all=True)["moves"]), self.page(show_all=True)["has_more"]),
			(buyer.MOVES + 2, False),
		)

	def test_a_visitor_has_no_page(self):
		frappe.set_user("Guest")
		self.assertIsNone(buyer.get_points_page())
		frappe.set_user("Administrator")

	def test_a_change_of_the_program_reaches_the_pages_already_drawn(self):
		for doctype, name in ((loyalty.SETTINGS, loyalty.SETTINGS), ("Loyalty Program", LEVELS)):
			with self.subTest(doctype=doctype):
				frappe.local._commera_sf_dirty_domains = set()
				frappe.get_doc(doctype, name).save(ignore_permissions=True)
				self.assertTrue(is_domain_dirty(("shop",)))
