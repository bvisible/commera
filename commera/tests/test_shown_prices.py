# //// Neoffice — added file (no upstream equivalent)
"""A Pricing Rule of the ERP that lowers the price of one piece lowers it everywhere a shopper reads it: the page, the card,
the lists, the search and the feed say what the cart charges, and the price before it is struck through."""

from contextlib import contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import erpnext
import frappe
from erpnext.accounts.doctype.pricing_rule import pricing_rule
from erpnext.accounts.doctype.pricing_rule import utils as engine
from frappe.utils import add_days, flt, today

from commera import product_questions, quick_order, shop
from commera.catalog import grid as utils
from commera.checkout.prices import price_regular_lines
from commera.checkout.session import save_cart_quotation
from commera.checkout.stock import get_cart_price
from commera.customers.party import get_party
from commera.discounts.cart_context import get_sale_states
from commera.discounts.preview import get_preview_quotation
from commera.discovery import llms_txt, merchant_feed
from commera.emails import notifications
from commera.localization.market_prices import MarketPrices
from commera.neo_core import get_new_customer_group
from commera.platform.store_config import get_store_company
from commera.sdk import catalog
from commera.search import engine_limits
from commera.search import query as search_query
from commera.search.neo_facets import read_price_range_and_cuts
from commera.storefront.cache import clear_all_storefront_caches, is_retail_cache_user
from commera.tests import test_cart_checkout
from commera.tests.guest_gate_support import VISITOR
from commera.tests.test_promotion import PRODUCT, PromotionCase
from commera.webshop_catalog.shown_prices import Effect, make_cart

ENGINE = "erpnext.accounts.doctype.pricing_rule.pricing_rule.get_pricing_rule_for_item"
AMOUNT = {"rate_or_discount": "Discount Amount", "discount_percentage": 0}
FIXED = {"rate_or_discount": "Rate", "discount_percentage": 0}


def get_rules() -> dict[str, tuple[dict, float]]:
	"""{what the rule says: (its fields, what one piece at 49.90 costs then)}. The whole suite runs past midnight: the days are read
	when a test starts, not when this file is loaded."""
	return {
		"a share": ({"discount_percentage": 20}, 39.92),
		"an amount": ({**AMOUNT, "discount_amount": 4.9}, 45.0),
		"a price": ({**FIXED, "rate": 30}, 30.0),
		"a price above the list's": ({**FIXED, "rate": 60}, 60.0),
		"a margin": (
			{"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 5},
			54.9,
		),
		"a margin, then a share": (
			{"discount_percentage": 50, "margin_type": "Percentage", "margin_rate_or_amount": 20},
			29.94,
		),
		"one piece is enough": ({"min_qty": 1}, 44.91),
		"from three pieces": ({"min_qty": 3}, 49.9),
		"from an amount one piece reaches": ({"min_amt": 49.9}, 44.91),
		"from an amount it does not reach": ({"min_amt": 50}, 49.9),
		"up to an amount it passes": ({"max_amt": 49}, 49.9),
		"any of several articles": ({"mixed_conditions": 1}, 44.91),
		"two of several articles": ({"mixed_conditions": 1, "min_qty": 2}, 49.9),
		"what was bought before counts": (
			{"is_cumulative": 1, "min_qty": 2, "valid_from": today(), "valid_upto": today()},
			49.9,
		),
		"not yet": ({"valid_from": add_days(today(), 1)}, 49.9),
		"no longer": ({"valid_from": add_days(today(), -9), "valid_upto": add_days(today(), -1)}, 49.9),
		"a condition the cart meets": ({"condition": "order_type == 'Shopping Cart'"}, 44.91),
		"a condition it does not": ({"condition": "order_type == 'Maintenance'"}, 49.9),
		"a code to type": ({"coupon_code_based": 1}, 49.9),
		"a check at the till": ({"validate_applied_rule": 1}, 49.9),
	}


def choose_the_better(args, doc=None) -> list:
	"""An app that gives a customer the better of their own offer and the shop's (hook `choose_pricing_rules`)."""

	def weigh(rules):
		price = flt(args.price_list_rate)
		for rule in rules:
			if rule.rate_or_discount == "Rate":
				price = rule.rate * args.conversion_factor
		return price - sum(price * flt(r.discount_percentage) / 100 + flt(r.discount_amount) for r in rules)

	return min(
		(
			engine.get_pricing_rules(args, doc, keep=lambda rule, own=own: bool(rule.customer) is own)
			for own in (True, False)
		),
		key=weigh,
	)


def choose_the_stronger(args, doc=None) -> list:
	"""An app that takes the stronger of two offers of the same rank (hook `choose_pricing_rules`), where ERPNext refuses the
	sale (MultiplePricingRuleConflict)."""

	def cost(rules):
		price = flt(args.price_list_rate)
		for rule in rules:
			price = rule.rate if rule.rate_or_discount == "Rate" else price
			price -= price * flt(rule.discount_percentage) / 100 + flt(rule.discount_amount)
		return price

	seen = set()
	# Asked as an order: of a shop's cart ERPNext takes the first of two offers without a word, where it refuses the order.
	as_an_order = frappe._dict(args, for_shopping_cart=0, order_type=None)
	try:
		return engine.get_pricing_rules(as_an_order, doc, keep=lambda rule: not seen.add(rule.name))
	except engine.MultiplePricingRuleConflict:
		frappe.clear_last_message()
		alone = [
			engine.get_pricing_rules(as_an_order, doc, keep=lambda rule, one=one: rule.name == one)
			for one in seen
		]
		return min(alone, key=cost)


class ShownPriceCase(PromotionCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		# The rules a site already has would say who reads what.
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)
		self.sell_from_the_company()
		self.refresh()

	def sell_from_the_company(self):
		"""The base takes the last warehouse written on the site, whosever it is: the order of a cart is refused from another
		company's."""
		settings = ("Commera Settings", "Commera Settings")
		own = {
			"company": get_store_company(),
			"is_group": 0,
			"disabled": 0,
			"warehouse_type": ["is", "not set"],
		}
		self.warehouse = frappe.db.get_value("Warehouse", own)
		self.addCleanup(frappe.clear_document_cache, *settings)
		frappe.db.set_single_value(settings[0], "ecommerce_warehouse", self.warehouse)
		frappe.clear_document_cache(*settings)

	@contextmanager
	def rule_on(self, item_codes=(), **values):
		rule = self.make_rule(item_codes, **values)
		try:
			yield rule
		finally:
			self.drop_rule(rule)

	@contextmanager
	def cache_on(self):
		"""The shared cache, as in production: off in a test."""
		before = frappe.flags.get("enable_storefront_cache_in_test")
		# What the test has just written would keep this request out of the shared cache.
		clear_all_storefront_caches()
		frappe.flags.enable_storefront_cache_in_test = True
		self.forget_the_request()
		try:
			yield
		finally:
			frappe.flags.enable_storefront_cache_in_test = before
			self.refresh()

	def forget_the_request(self):
		"""The next read is another request's."""
		frappe.local._commera_sf_request_memo = {}

	def set_list_price(self, item_code, rate, price_list=None):
		where = {"item_code": item_code, "price_list": price_list or self.default_price_list}
		if name := frappe.db.exists("Item Price", where):
			frappe.db.set_value("Item Price", name, "price_list_rate", rate)
		else:
			frappe.get_doc({"doctype": "Item Price", "price_list_rate": rate, **where}).insert()
		self.refresh()

	def read_page(self, page=None) -> dict:
		"""{item: (its price, the price struck through)} on the page of the product."""
		route = frappe.db.get_value(PRODUCT, (page or self.second).name, "route")
		variants = catalog.get_product(route)["variants"]
		return {variant["id"]: (variant["price"], variant["compare_at_price"]) for variant in variants}

	def read_card(self, page=None) -> tuple:
		cards = utils.get_product_list_qb(product_list=[(page or self.second).name])
		[card] = catalog.get_product_cards(cards)
		return card["price"], card["compare_at_price"]

	def pay(self, item_code=None, user=None) -> float:
		"""What the cart charges for one piece."""
		lines = [{"item_code": item_code or self.second_size, "qty": 1}]
		return get_preview_quotation(lines, user=user).items[0].rate

	def save_cart(self, user) -> list[float]:
		"""What the cart of a customer charges for one piece when it is saved, then saved again."""
		frappe.set_user(user)
		self.refresh()
		cart = get_preview_quotation([{"item_code": self.second_size, "qty": 1}], user=user)
		charged = [save_cart_quotation(cart).items[0].rate for _time in range(2)]
		frappe.set_user("Administrator")
		self.refresh()
		return charged

	def sell_at(self, price, on_sale: bool):
		"""The article at `price`: its first price, or a sale price, which ERPNext looks for by itself."""
		self.set_list_price(self.second_size, 100 if on_sale else price)
		if on_sale:
			self.set_list_price(self.second_size, price, self.sale_price_list)

	def sell_by_the_box(self):
		item = frappe.get_doc("Item", self.second_size)
		item.append("uoms", {"uom": "Box", "conversion_factor": 6})
		item.sales_uom = "Box"
		item.save(ignore_permissions=True)
		self.refresh()

	def set_group_and_brand(self) -> dict:
		"""The group, the one above it and the brand of the article."""
		above = self.make_group("ZZ Above", self.get_root_group(), 1)
		group = self.make_group("ZZ Below", above, 0)
		brand = frappe.get_doc({"doctype": "Brand", "brand": f"ZZ {self.suffix}"}).insert().name
		for item_code in (self.second_template, self.second_size):
			frappe.db.set_value("Item", item_code, {"item_group": group, "brand": brand})
			frappe.clear_document_cache("Item", item_code)
		return {
			"code": {"item_codes": [self.second_size]},
			"model": {"item_codes": [self.second_template]},
			"group": {"item_groups": [group]},
			"group above": {"item_groups": [above]},
			"brand": {"apply_on": "Brand", "items": [], "brands": [{"brand": brand}]},
		}

	def assert_shown(self, price, before):
		"""The page and the card say `price`, strike `before`, and the cart charges it."""
		self.assertEqual(self.read_page()[self.second_size], (price, before))
		self.assertEqual(self.read_card(), (price, before))
		self.assertEqual(self.pay(), price)

	def choose_by(self, choice):
		"""The rules chosen as an app chooses them, by the hook of our ERPNext."""
		if "keep" not in engine.get_pricing_rules.__code__.co_varnames:
			self.skipTest("this ERPNext lets no app choose between two rules")
		hooks, chosen = frappe.get_hooks, [f"{__name__}.{choice.__name__}"]
		self.enterContext(
			patch.object(
				frappe,
				"get_hooks",
				lambda hook=None, *rest, **named: (
					chosen if hook == "choose_pricing_rules" else hooks(hook, *rest, **named)
				),
			)
		)

	def assert_kept_answers_are_right(self, price, user):
		"""The article at another price stands for another article: no epoch moves, so the answers kept serve."""
		where = {"item_code": self.second_size, "price_list": self.default_price_list}
		frappe.db.set_value("Item Price", frappe.db.exists("Item Price", where), "price_list_rate", price)
		self.forget_the_request()
		frappe.set_user(user)
		self.assertEqual(self.read_rate(MarketPrices.current()), self.pay(user=user))
		frappe.set_user("Administrator")

	def read_rate(self, prices) -> float:
		sale, compare_at = prices.get_shown_rates([self.second_size])
		return prices.price(sale.get(self.second_size), compare_at.get(self.second_size))

	def list_pages(self, sort="default", **filters) -> list[str]:
		names = [self.variant.name, self.second.name]
		return [card["name"] for card in utils.get_product_list_qb(filters, names, sort_by=sort)]


class TestShownPrices(ShownPriceCase):
	def test_a_rule_shows_its_price_and_strikes_the_one_before(self):
		self.set_list_price(self.second_size, 189)
		self.assert_shown(189, None)
		self.make_rule([self.second_size], discount_percentage=15)
		self.assert_shown(160.65, 189)

	def test_every_kind_of_rule_shows_what_the_cart_charges(self):
		self.set_list_price(self.second_size, 49.9)
		for says, (values, paid) in get_rules().items():
			with self.subTest(says), self.rule_on([self.second_size], **values):
				self.assertEqual(self.pay(), paid)
				self.assert_shown(paid, 49.9 if paid < 49.9 else None)

	def test_every_kind_of_rule_on_a_sale_price_and_in_a_saved_cart(self):
		# ERPNext finds a sale price after it has weighed the rules: an amount was compared with 0
		self.sell_at(49.9, on_sale=True)
		buyer = self.create_shopper()
		for says, (values, paid) in get_rules().items():
			with self.subTest(says), self.rule_on([self.second_size], **values):
				self.assertEqual(self.pay(), paid)
				self.assert_shown(paid, 100)
				self.assertEqual(self.save_cart(buyer), [paid, paid])

	def test_a_rule_on_several_articles_named_by_their_group_or_their_brand(self):
		kinds = {
			"a share": ({"discount_percentage": 10}, 72),
			"an amount": ({**AMOUNT, "discount_amount": 5}, 75),
			"a price": ({**FIXED, "rate": 30}, 30),
			"a margin": (
				{"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 5},
				85,
			),
		}
		buyer, named = self.create_shopper(), self.set_group_and_brand()
		for on_sale in (False, True):
			self.sell_at(80, on_sale)
			for says, (values, paid) in kinds.items():
				for what, where in named.items():
					with (
						self.subTest(says, what=what, on_sale=on_sale),
						self.rule_on(**where, **values, mixed_conditions=1),
					):
						self.assert_shown(paid, self.read_page()[self.second_size][1])
						self.assertEqual(self.save_cart(buyer), [paid] * 2)

	def test_the_article_that_gives_a_price_to_a_group_keeps_its_own(self):
		self.sell_at(80, on_sale=True)
		self.set_list_price(self.size_item_codes[0], 20, self.sale_price_list)
		[group] = self.set_group_and_brand()["group"]["item_groups"]
		given = {"apply_rule_on_other": "Item Group", "other_item_group": group, "min_qty": 1}
		self.make_rule([self.size_item_codes[0]], **FIXED, rate=7, **given)
		lines = [{"item_code": code, "qty": 1} for code in (self.size_item_codes[0], self.second_size)]
		# ERPNext gives the 7 on a colleague's screen alone: its server leaves both lines.
		self.assertEqual([row.rate for row in get_preview_quotation(lines).items], [20, 80])
		self.assertEqual(self.read_page(self.variant)[self.size_item_codes[0]][0], 20)
		self.assertEqual(self.read_page()[self.second_size][0], 80)

	def test_the_totals_of_the_company_are_in_its_currency(self):
		line = dict.fromkeys(("name", "item_group", "brand", "uom", "stock_uom"), "ZZ") | {
			"factor": 1,
			"price": 60,
		}
		prices = MarketPrices.current()
		self.assertEqual(make_cart(prices, line)[0].base_grand_total, 60)
		with patch("erpnext.setup.utils.get_exchange_rate", return_value=0.5):
			cart, _row = make_cart(replace(prices, currency="ZZC"), line)
		self.assertEqual((cart.grand_total, cart.base_grand_total, cart.base_total), (60, 30, 30))

	def test_the_document_of_a_colleague_is_left_to_the_erp(self):
		answer = {
			"price_or_product_discount": "Price",
			"pricing_rule_for": "Rate",
			"has_pricing_rule_for_rate": True,
			"price_list_rate": 30,
			"apply_rule_on": "item_group",
			"apply_rule_on_other_items": '["ZZ Several"]',
		}
		# A price in another currency: ERPNext writes 0, the shop keeps the price of the list.
		of_another = {**answer, "has_pricing_rule_for_rate": False, "price_list_rate": 0}
		for market, says, price in (
			(None, answer, 30),
			("primary", answer, 30),
			(None, of_another, 0),
			("primary", of_another, 80),
		):
			quotation = frappe.new_doc("Quotation", commera_market=market)
			line = {"item_code": self.second_size, "item_group": "ZZ Several", "price_list_rate": 80}
			row = quotation.append("items", line)
			quotation.apply_pricing_rule_on_items(row, frappe._dict(says))
			self.assertEqual(row.price_list_rate, price, (market, says))

	def test_a_line_another_app_sells_at_nothing_stays_free(self):
		self.sell_at(80, on_sale=True)
		cart = get_preview_quotation([{"item_code": self.second_size, "qty": 1}])
		for price, kept in ((0, 0), (None, 80)):
			cart.items[0].price_list_rate = price
			price_regular_lines(cart, MarketPrices.current())
			self.assertEqual(cart.items[0].price_list_rate, kept)

	def test_one_article_and_a_model_under_the_same_rule(self):
		small, _medium = self.size_item_codes
		self.make_rule([small, self.second_template], mixed_conditions=1)
		for first, then in ((self.variant, self.second), (self.second, self.variant)):
			with self.cache_on():
				for page in (first, then):
					for item_code, (price, _before) in self.read_page(page).items():
						self.assertEqual(price, self.pay(item_code), item_code)

	def test_the_cents_are_rounded_as_the_cart_rounds_them(self):
		self.make_rule([self.second_size], discount_percentage=15)
		for rate in (49.9, 0.1, 3.3, 12.35, 99.95, 1999.99, 7.77):
			with self.subTest(rate):
				self.set_list_price(self.second_size, rate)
				self.assert_shown(self.pay(), rate)

	def test_frappe_16_rounds_the_discount_and_15_the_price_left(self):
		share, both = Effect(percent=10), Effect(percent=10, margin_type="Percentage", margin=5)
		self.assertEqual((share.leave(19.95), share._replace(by_steps=True).leave(19.95)), (17.96, 17.95))
		self.assertEqual((both.leave(1.55), both._replace(by_steps=True).leave(1.55)), (1.46, 1.47))
		self.make_rule([self.second_size], discount_percentage=10)
		# The bounds are rounded by SQL: half a cent goes up, as in a shop that rounds the commercial way.
		self.enterContext(self.change_settings("System Settings", rounding_method="Commercial Rounding"))
		for rate in (19.95, 0.55, 0.45, 1.15):
			with self.subTest(rate):
				self.set_list_price(self.second_size, rate)
				self.assert_shown(self.pay(), rate)
				rows = read_price_range_and_cuts(self.sale_price_list, self.default_price_list, 0)
				[lowest] = [float(row.lowest) for row in rows if row.page == self.second.name]
				self.assertEqual(lowest, self.pay())

	def test_a_rate_of_the_list_with_more_decimals_than_the_cart(self):
		self.make_rule([self.second_size], discount_percentage=10)
		self.set_list_price(self.second_size, 12.346)
		self.assertEqual(self.read_page()[self.second_size][0], self.pay())
		[card] = utils.get_product_list_qb({}, [self.second.name], sort_by="price_low")
		self.assertEqual(card["effective_price"], self.pay())
		rows = read_price_range_and_cuts(self.sale_price_list, self.default_price_list, 0)
		[row] = [row for row in rows if row.page == self.second.name]
		self.assertEqual(float(row.lowest), self.pay())

	def test_a_rule_on_the_model_its_group_or_its_brand(self):
		for named, values in self.set_group_and_brand().items():
			with self.subTest(named), self.rule_on(**values):
				self.assert_shown(9, 10)
				self.assertEqual(self.read_page(self.variant)[self.size_item_codes[0]], (10, None))

	def test_of_two_rules_the_one_the_cart_takes(self):
		self.make_rule([self.second_size], discount_percentage=10, priority="1")
		self.make_rule([self.second_size], discount_percentage=30, priority="5")
		self.assert_shown(7, 10)

	def test_of_two_rules_of_the_same_rank_the_stronger_at_every_price(self):
		"""20 % off, or 5.00 off: a visitor reads and pays the first above 25.00, the second below."""
		self.choose_by(choose_the_stronger)
		off = {**AMOUNT, "discount_amount": 5}
		for says, rules, prices in (
			("a share and an amount", [{"discount_percentage": 20}, off], {20: 15, 25: 20, 30: 24, 50: 40}),
			(
				"a share and a price",
				[{"discount_percentage": 20}, {**FIXED, "rate": 16}],
				{18: 14.4, 20: 16, 30: 16},
			),
			(
				"three of them",
				[{"discount_percentage": 20}, off, {**FIXED, "rate": 30}],
				{10: 5, 30: 24, 50: 30},
			),
		):
			made = [self.make_rule([self.second_size], **rule) for rule in rules]
			for order in (list(prices), list(prices)[::-1]):
				with self.cache_on():
					for price in order:
						with self.subTest(says, price=price):
							self.assert_kept_answers_are_right(price, VISITOR)
							self.assertEqual(self.pay(user=VISITOR), prices[price])
			for rule in made:
				self.drop_rule(rule)

	def test_two_rules_that_add_up(self):
		self.set_list_price(self.second_size, 80)
		together = {"apply_multiple_pricing_rules": 1}
		self.make_rule([self.second_size], discount_percentage=10, priority="1", **together)
		self.make_rule([self.second_size], **AMOUNT, discount_amount=5, priority="2", **together)
		self.assertLess(self.pay(), 75)
		self.assert_shown(self.pay(), 80)

	def test_two_rules_that_add_up_on_a_sale_price(self):
		self.sell_at(80, on_sale=True)
		together = {"apply_multiple_pricing_rules": 1}
		self.make_rule([self.second_size], discount_percentage=10, priority="1", **together)
		self.make_rule([self.second_size], **AMOUNT, discount_amount=5, priority="2", **together)
		self.assertEqual(self.save_cart(self.create_shopper()), [67, 67])
		self.assert_shown(67, 100)

	def test_two_rules_that_add_up_are_asked_once_for_each_price(self):
		together = {"apply_multiple_pricing_rules": 1}
		self.make_rule([self.item_template], discount_percentage=10, priority="1", **together)
		self.make_rule([self.item_template], **AMOUNT, discount_amount=1, priority="2", **together)
		self.assertEqual(self.count_questions(self.variant), 2)  # which rules, then what they give at 10
		self.assertEqual({price for price, _before in self.read_page(self.variant).values()}, {8})

	def test_the_rule_comes_off_the_sale_price_and_the_first_price_stays_struck(self):
		self.set_list_price(self.second_size, 100)
		self.set_list_price(self.second_size, 80, self.sale_price_list)
		self.make_rule([self.second_size], discount_percentage=10)
		self.assert_shown(72, 100)

	def test_a_rule_of_another_list_another_company_or_that_gives_an_article(self):
		self.set_list_price(self.second_size, 100, self.sale_price_list)
		self.set_list_price(self.second_size, 100)
		other = self.make_price_list("Other")
		given = {"price_or_product_discount": "Product", "same_item": 1, "free_qty": 1, "min_qty": 1}
		for says, values, paid in (
			("another list", {"for_price_list": other}, 100),
			("this list", {"for_price_list": self.sale_price_list}, 90),
			("an article given", given, 100),
		):
			with self.subTest(says), self.rule_on([self.second_size], **values):
				self.assert_shown(paid, 100 if paid < 100 else None)

	def test_a_discount_on_another_article(self):
		small, _medium = self.size_item_codes
		other = {"apply_rule_on_other": "Item Code", "other_item_code": small, "min_qty": 1}
		self.make_rule([self.second_size], discount_percentage=50, **other)
		self.assertEqual(self.read_page()[self.second_size][0], self.pay())
		self.assertEqual(self.read_page(self.variant)[small][0], self.pay(small))
		self.assertEqual(self.pay(), 10)

	def test_a_discount_given_to_the_model_the_article_is_a_size_of(self):
		other = {"apply_rule_on_other": "Item Code", "other_item_code": self.second_template, "min_qty": 1}
		self.make_rule([self.second_size], discount_percentage=50, **other)
		self.assert_shown(5, 10)
		self.assertEqual(self.save_cart(self.create_shopper()), [5, 5])

	def test_a_discount_given_to_one_model_is_not_shown_on_the_other_that_gives_it(self):
		"""Both are found by the same rule, at the same price: the answer kept for one served the other."""
		small, _medium = self.size_item_codes
		other = {"apply_rule_on_other": "Item Code", "other_item_code": self.second_template, "min_qty": 1}
		for says, values, paid in (
			("a share", {"discount_percentage": 50}, 5),
			("an amount", {**AMOUNT, "discount_amount": 4}, 6),
			("a price", {**FIXED, "rate": 3}, 3),
		):
			with self.rule_on([small, self.second_size], **values, **other):
				for order in ((self.variant, self.second), (self.second, self.variant)):
					with self.subTest(says, first=order[0].name), self.cache_on():
						shown = {
							code: price
							for page in order
							for code, (price, _was) in self.read_page(page).items()
						}
						self.assertEqual((shown[small], shown[self.second_size]), (10, paid))
						self.assertEqual((self.pay(small), self.pay()), (10, paid))

	def test_a_rule_that_mixes_its_articles_and_names_another(self):
		"""The form of ERPNext never offers the two together, an import does: it gives its price to the articles it is set on."""
		if not hasattr(pricing_rule, "select_pricing_rules"):
			self.skipTest("ERPNext 15 reads the rule of a saved line again, for the other article alone")
		small, _medium = self.size_item_codes
		both = {"mixed_conditions": 1, "apply_rule_on_other": "Item Code", "other_item_code": small}
		buyer = self.create_shopper()
		for code in (self.second_size, self.second_template):
			for values, paid in (({"discount_percentage": 50}, 5), ({**FIXED, "rate": 3}, 3)):
				with self.subTest(code=code, paid=paid), self.rule_on([code], **values, **both, min_qty=1):
					self.assert_shown(paid, 10)
					self.assertEqual(self.save_cart(buyer), [paid, paid])

	def test_a_price_for_another_article_leaves_the_one_that_gives_it(self):
		self.sell_at(100, on_sale=True)
		other = {"apply_rule_on_other": "Item Code", "other_item_code": self.size_item_codes[0]}
		with self.rule_on([self.second_size], **FIXED, rate=10, min_qty=1, **other):
			self.assertEqual(self.pay(), 100)
			self.assert_shown(100, None)
		margin = {"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 5}
		self.make_rule([self.second_size], **margin, min_qty=1, **other)
		self.assertEqual(self.pay(), 105)  # as ERPNext does with a margin
		self.assert_shown(105, None)

	def test_a_discount_for_one_unit_of_sale(self):
		by_the_box = {"items": [{"item_code": self.second_size, "uom": "Box"}]}
		self.make_rule(**by_the_box)
		self.assert_shown(10, None)
		self.sell_by_the_box()
		self.assert_shown(54, 60)

	def test_a_price_with_no_unit_is_the_price_of_the_piece(self):
		where = {"item_code": self.second_size, "price_list": self.default_price_list}
		self.sell_by_the_box()
		frappe.db.set_value("Item Price", where, "uom", "")  # as an old import left it
		self.refresh()
		self.assert_shown(60, None)
		self.make_rule([self.second_size])
		self.assert_shown(54, 60)

	def test_without_a_rule_the_erp_is_never_asked(self):
		with patch(ENGINE, side_effect=AssertionError("asked")):
			self.assertEqual(self.read_page()[self.second_size], (10, None))
			self.assertEqual(self.read_card(), (10, None))

	def test_the_erp_is_asked_once_for_the_sizes_of_a_model(self):
		by_the_piece = [{"item_code": self.item_template, "uom": "Nos"}]
		for says, values in {
			"a share": {},
			"for a unit of sale": {"items": by_the_piece},
			"any of several articles": {"mixed_conditions": 1},
			"from an amount": {"min_amt": 5},
		}.items():
			with self.subTest(says), self.rule_on([self.item_template], **values):
				self.assertEqual(self.count_questions(self.variant), 1)

	def count_questions(self, page) -> int:
		with (
			patch("commera.storefront.cache.is_cache_enabled", return_value=False),
			patch(ENGINE, wraps=pricing_rule.get_pricing_rule_for_item) as asked,
		):
			self.read_page(page)
		return asked.call_count

	def test_a_page_shows_no_message_of_the_erp(self):
		self.make_rule([self.second_size], min_qty=2, threshold_percentage=60)
		frappe.clear_messages()
		self.assertEqual(self.read_page()[self.second_size], (10, None))
		self.assertEqual(frappe.get_message_log(), [])

	def test_a_rule_the_erp_cannot_read_leaves_the_page_open(self):
		self.make_rule([self.second_size])
		with patch(ENGINE, side_effect=frappe.ValidationError("broken")):
			self.assertEqual(self.read_page()[self.second_size], (10, None))


class TestShownPricesInLists(ShownPriceCase):
	def setUp(self):
		super().setUp()
		self.set_list_price(self.second_size, 12)
		self.make_rule([self.second_size], discount_percentage=50)

	def test_the_order_and_the_bounds_follow_the_price_shown(self):
		first, second = self.variant.name, self.second.name  # 10, then 12 less a half
		self.assertEqual(self.list_pages("price_low"), [second, first])
		self.assertEqual(self.list_pages("price_high"), [first, second])
		self.assertEqual(self.list_pages("discount"), [second, first])
		self.assertEqual(self.list_pages(max_price=7), [second])
		self.assertEqual(self.list_pages(min_price=7), [first])
		self.assertEqual(self.list_pages(min_discount=50), [second])
		self.assertEqual(self.list_pages(has_discount=1), [second])

	def test_a_rule_on_several_models_reaches_the_lists(self):
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)  # the one of the class
		self.make_rule([self.second_template], discount_percentage=50, mixed_conditions=1)
		first, second = self.variant.name, self.second.name  # 10, then 12 less a half
		self.assertEqual(self.list_pages("price_low"), [second, first])
		self.assertEqual(self.list_pages("price_high"), [first, second])
		self.assertEqual(self.list_pages(max_price=7), [second])
		self.assertEqual(self.list_pages(min_discount=50), [second])
		self.assertEqual(self.read_card(), (6, 12))
		self.assertEqual(engine_limits.suggest([second])[0]["effective_price"], 6)
		self.assertEqual(self.pay(), 6)

	def test_a_list_sorted_by_price_shows_the_same_price(self):
		names = [self.variant.name, self.second.name]
		cards = catalog.get_product_cards(utils.get_product_list_qb({}, names, sort_by="price_low"))
		self.assertEqual([(card["price"], card["compare_at_price"]) for card in cards], [(6, 12), (10, None)])

	def test_the_range_of_the_filter_starts_at_the_price_shown(self):
		self.set_list_price(self.second_size, 0.02)
		rows = read_price_range_and_cuts(self.sale_price_list, self.default_price_list, 10)
		[row] = [row for row in rows if row.page == self.second.name]
		self.assertEqual((float(row.lowest), float(row.percent)), (0.01, 50))

	def test_several_sizes_the_card_shows_the_cheapest(self):
		small, medium = self.size_item_codes
		self.set_list_price(small, 20)
		self.set_list_price(medium, 24)
		self.make_rule([medium], discount_percentage=50)
		self.assertEqual(self.read_page(self.variant), {small: (20, None), medium: (12, 24)})
		self.assertEqual(self.read_card(self.variant), (12, 24))

	def test_a_text_search_is_ordered_by_the_price_shown(self):
		names = [self.variant.name, self.second.name]
		index = SimpleNamespace(
			can_rank=lambda term: True,
			search_products=lambda filters, *args: names if filters == TEXT else [],
		)
		with (
			patch.object(search_query, "get_search_engine", return_value=index),
			patch.object(engine_limits, "index_can_list", return_value=True),
		):
			for sort, bounds, found in (
				("price_low", {}, names[::-1]),
				("price_high", {}, names),
				("default", {"max_price": 7}, names[1:]),
			):
				with self.subTest(sort, **bounds):
					page = catalog.list_products(query="mistyped", sort=sort, page_size=48, **bounds)
					self.assertEqual([card["id"] for card in page["products"]], found)
					self.assertEqual(page["total"], len(found))

	def test_a_word_that_finds_more_than_the_index_gives_is_read_in_the_database(self):
		asked = {"search": "Val", "max_price": 7}
		with patch.object(search_query, "get_matched_products", return_value=[self.variant.name] * 1000):
			self.assertEqual(engine_limits.match_first(asked, "default"), (asked, "default"))

	def test_the_suggestions_say_the_price_shown(self):
		with patch.object(
			search_query, "build_product_cards", side_effect=AssertionError("the index's prices")
		):
			[card] = engine_limits.suggest([self.second.name])
		self.assertEqual((card["effective_price"], card["default_price"]), (6, 12))


TEXT = {"search": "mistyped"}


class TestShownPricesElsewhere(ShownPriceCase):
	def setUp(self):
		super().setUp()
		self.make_rule([self.second_size], discount_percentage=50)
		self.code = self.second_size

	def test_what_reads_a_price_outside_the_page_says_the_same(self):
		prices = MarketPrices.current()
		self.assertEqual(get_cart_price(self.code), (10, 5))
		self.assertEqual(quick_order.get_rates([self.code], prices), {self.code: (5, 10)})
		self.assertEqual(product_questions.get_public_price(self.code)["amount"], 5)
		[item] = catalog.get_items([self.code]).values()
		self.assertEqual((item["price"], item["list_price"]), (5, 10))
		back = notifications.get_back_in_stock_context(self.code, self.second)["product"]
		self.assertEqual((back["price"], back["was_price"]), (5, 10))

	def test_the_feed_of_google_says_the_price_of_the_page(self):
		product = frappe.get_doc(PRODUCT, self.second.name).as_dict()
		batch = merchant_feed.ProductBatch([product], MarketPrices.of(None), self.warehouse)
		variant = batch.get_variant({"item_code": self.code, "size": "S"})
		self.assertEqual((variant["price"], variant["compare_at_price"]), (5, 10))

	def test_the_lists_themselves_are_read_without_the_rule(self):
		# the cart and the shop's own discounts start from the lists: the ERP takes its rule off once, not twice
		sale, compare_at = MarketPrices.current().get_base_rates([self.code])
		self.assertEqual((sale, compare_at), ({}, {self.code: 10}))
		quotation = get_preview_quotation([{"item_code": self.code, "qty": 1}])
		self.assertEqual(quotation.items[0].rate, 5)
		self.assertEqual(get_sale_states(quotation, [self.code]), {self.code: False})


class TestShownPricesOfOneCustomer(ShownPriceCase):
	def setUp(self):
		super().setUp()
		self.buyer, self.other = self.create_shopper(), self.create_shopper()
		self.customer = {}
		for user in (self.buyer, self.other):
			frappe.set_user(user)
			self.customer[user] = get_party().name
		frappe.set_user("Administrator")

	def read_as(self, user):
		frappe.set_user(user)
		self.refresh()
		return self.read_page()[self.second_size], self.read_card(), is_retail_cache_user()

	def test_a_rule_for_one_customer_is_shown_to_them_alone(self):
		self.make_rule([self.second_size], applicable_for="Customer", customer=self.customer[self.buyer])
		self.assertEqual(self.read_as(self.buyer), ((9, 10), (9, 10), False))
		self.assertEqual(self.pay(user=self.buyer), 9)
		self.assertEqual(self.read_as(self.other), ((10, None), (10, None), True))
		self.assertEqual(self.read_as(VISITOR), ((10, None), (10, None), False))

	def test_a_rule_on_several_models_from_the_price_of_the_buyer(self):
		"""From the list of their own, then for them alone."""
		own = self.make_price_list("Own")
		self.set_list_price(self.second_size, 8, own)
		frappe.db.set_value("Customer", self.customer[self.buyer], "default_price_list", own)
		frappe.clear_document_cache("Customer", self.customer[self.buyer])
		of_the_model = {"item_codes": [self.second_template], "mixed_conditions": 1}
		for_them = {"applicable_for": "Customer", "customer": self.customer[self.buyer]}
		for says, values, theirs, everybodys in (
			("a share", {"discount_percentage": 25}, 6, 7.5),
			("an amount", {**AMOUNT, "discount_amount": 3}, 5, 7),
			("a share for them", {"discount_percentage": 25, **for_them}, 6, 10),
			("an amount for them", {**AMOUNT, "discount_amount": 3, **for_them}, 5, 10),
		):
			with self.subTest(says), self.rule_on(**of_the_model, **values):
				for user, price in ((self.buyer, theirs), (self.other, everybodys)):
					page, card, _shared = self.read_as(user)
					self.assertEqual((page[0], card[0], self.pay(user=user)), (price,) * 3)
					self.assertEqual(self.save_cart(user), [price, price])

	def make_pro(self) -> str:
		"""The group the buyer is moved to."""
		group = {"doctype": "Customer Group", "customer_group_name": f"ZZ Pro {self.suffix}"}
		group = frappe.get_doc(group).insert(ignore_permissions=True).name
		frappe.db.set_value("Customer", self.customer[self.buyer], "customer_group", group)
		frappe.clear_document_cache("Customer", self.customer[self.buyer])
		return group

	def test_a_rule_for_a_group_of_customers(self):
		self.make_rule([self.second_size], applicable_for="Customer Group", customer_group=self.make_pro())
		self.assertEqual(self.read_as(self.buyer), ((9, 10), (9, 10), False))
		self.assertEqual(self.pay(user=self.buyer), 9)
		self.assertEqual(self.read_as(self.other), ((10, None), (10, None), True))
		self.assertEqual(self.pay(user=self.other), 10)

	def test_a_visitor_reads_and_pays_as_the_customer_their_order_will_make(self):
		self.make_pro()
		new = get_new_customer_group()
		self.make_rule([self.second_size], applicable_for="Customer Group", customer_group=new)
		self.assertEqual(self.read_as(VISITOR), ((9, 10), (9, 10), False))
		self.assertEqual(self.pay(), 9)
		self.assertEqual(self.read_as(self.other), ((9, 10), (9, 10), True))
		self.assertEqual(self.pay(user=self.other), 9)
		self.assertEqual(self.read_as(self.buyer), ((10, None), (10, None), False))
		self.assertEqual(self.pay(user=self.buyer), 10)

	def test_a_rule_whose_condition_reads_the_customer(self):
		condition = f"party_name == '{self.customer[self.buyer]}'"
		self.make_rule([self.second_size], condition=condition)
		self.assertEqual(self.read_as(self.buyer), ((9, 10), (9, 10), False))
		self.assertEqual(self.pay(user=self.buyer), 9)
		self.assertEqual(self.read_as(self.other), ((10, None), (10, None), False))
		self.assertEqual(self.read_as(VISITOR), ((10, None), (10, None), False))

	def test_a_kept_answer_never_serves_another_customer(self):
		self.make_rule([self.second_size], applicable_for="Customer", customer=self.customer[self.buyer])
		keys = set()
		for user in (self.buyer, self.other, VISITOR):
			frappe.set_user(user)
			self.refresh()
			keys.add(MarketPrices.current().cache_key)
		self.assertEqual(len(keys), 2)

	def test_the_file_for_the_assistants_is_never_a_customers(self):
		self.make_rule([self.second_size], applicable_for="Customer", customer=self.customer[self.buyer])
		with self.cache_on():
			files = []
			for user in (self.buyer, VISITOR):
				frappe.set_user(user)
				files.append(llms_txt.LlmsTxt().get_full())
		self.assertNotEqual(*files)

	def test_their_own_offer_against_the_shops(self):
		self.choose_by(choose_the_better)
		self.sell_by_the_box()
		mine = {"applicable_for": "Customer", "customer": self.customer[self.buyer]}
		together = {"apply_multiple_pricing_rules": 1}
		by_the_box = [{"item_code": self.second_size, "uom": "Box"}]
		cases = {  # {what the shop offers: (its rules, their own share, the prices of a piece, sold by six)}
			"an amount off": ([{**AMOUNT, "discount_amount": 30}], 10, (20, 49, 50, 51)),
			"a price": ([{**FIXED, "rate": 10}], 10, (8, 11, 11.2, 17)),
			"a price for the box": ([{**FIXED, "rate": 50, "items": by_the_box}], 10, (6, 9.2, 9.3, 16)),
			"two that add up": (
				[
					{"priority": "1", **together},
					{**AMOUNT, "discount_amount": 5, "priority": "2", **together},
				],
				25,
				(4, 5, 5.5, 5.6, 9),
			),
		}
		for says, (rules, share, prices) in cases.items():
			made = [self.make_rule([self.second_size], **rule) for rule in rules]
			made.append(self.make_rule([self.second_size], discount_percentage=share, **mine))
			for order in (prices, prices[::-1]):
				with self.cache_on():
					for price in order:
						with self.subTest(says, price=price):
							self.assert_kept_answers_are_right(price, self.buyer)
			for rule in made:
				self.drop_rule(rule)

	def test_two_shops_whose_visitors_are_not_in_the_same_group(self):
		club = self.make_pro()
		new = get_new_customer_group()
		for group, share in ((new, 10), (club, 20)):
			self.make_rule(
				[self.second_size],
				applicable_for="Customer Group",
				customer_group=group,
				discount_percentage=share,
			)
		frappe.set_user(VISITOR)
		keys = set()
		with self.cache_on():
			for group, price in ((None, 9), (club, 8)):
				self.forget_the_request()
				with patch.object(shop, "get_new_account_group", return_value=group):
					self.assertEqual(self.read_rate(MarketPrices.current()), price)
					found = utils.get_product_list_qb({"max_price": 8.5}, [self.second.name])
					self.assertEqual(len(found), int(price == 8))
					keys.add(MarketPrices.current().cache_key)
		self.assertEqual(len(keys), 2)

	def test_a_condition_on_the_market(self):
		self.make_rule([self.second_size], condition="commera_market == 'gulf'")
		here = MarketPrices.current()
		there = replace(here, handle="gulf")
		with self.cache_on():
			for prices, price in ((here, 10), (there, 9), (here, 10)):
				self.forget_the_request()
				self.assertEqual(self.read_rate(prices), price)
		self.assertNotEqual(here.cache_key, there.cache_key)

	def test_the_shared_page_stays_shared_without_such_a_rule(self):
		self.make_rule([self.second_size])
		self.assertEqual(self.read_as(self.buyer), ((9, 10), (9, 10), True))
