# //// Neoffice — added file (no upstream equivalent)
"""« Free delivery from CHF 100 » is a promise: whoever has CHF 100 of goods in the cart pays no delivery, however the
sum is split. ERPNext compares its rule with the total before tax, added up from lines rounded one by one."""

import unittest
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.shipping_rule.shipping_rule import ShippingRule
from frappe.utils import data, flt

from commera.api.admin.delivery_options import get_delivery_options, preview_delivery, save_shipping_rule_row
from commera.api.admin.home import has_shipping
from commera.checkout.delivery import get_cart_context
from commera.checkout.taxes import set_tax_template
from commera.commera_loyalty.cart import apply_gift_card
from commera.shipping import cart_delivery, free_delivery, shown_total
from commera.shipping.pricing import get_band_value, get_covering_band, get_enabled_services
from commera.shipping.rule_price import CONSTRAINT_METHOD, CONSTRAINTS, get_rule_amount
from commera.taxes import service
from commera.tests.test_admin_markets import make_user
from commera.tests.test_delivery_audience import AudienceCase, get_company
from commera.tests.test_gift_cards import make_card

HAS_CONSTRAINTS = hasattr(ShippingRule, CONSTRAINT_METHOD)
NORMAL, REDUCED = 8.1, 2.6
ROUNDING_METHODS = ("Banker's Rounding", "Banker's Rounding (legacy)", "Commercial Rounding")
CHARGE = 9


def get_rounding(method: str):
	rounded = data.rounded
	return lambda number, precision=0, _method=None: rounded(number, precision, method)


def get_account(**filters) -> str:
	return frappe.db.get_value("Account", {"company": get_company(), "is_group": 0, **filters})


class ShopWithRules(AudienceCase):
	"""A shop whose prices hold their tax, a second item at the reduced rate, and carts that ERPNext computes."""

	prices_include_tax = "Yes"

	def setUp(self):
		super().setUp()
		self.disable(*self.mine)
		self.company = get_company()
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
		self.tax_account = get_account(account_type="Tax") or self.make_tax_account()
		included = int(self.prices_include_tax == "Yes")
		self.template = self.make_template(NORMAL, included)
		self.set_shop(
			company=self.company,
			shipping_rule=None,
			taxes_enabled=1,
			default_tax_template=self.template,
			prices_include_tax=self.prices_include_tax,
		)
		self.reduced = self.make_item()
		self.give_own_rate(self.reduced, REDUCED)
		self.enterContext(patch.object(shown_total, "get_step", return_value=0.05))
		self.enterContext(patch.object(free_delivery, "get_step", return_value=0.05))

	def make_tax_account(self) -> str:
		"""A company without a chart of taxes has none, and ERPNext refuses any other account on an item's own rate."""
		filters = {"company": self.company, "is_group": 1, "root_type": "Liability"}
		account = {
			"doctype": "Account",
			"account_name": f"ZZ VAT {frappe.generate_hash(length=6)}",
			"company": self.company,
			"parent_account": frappe.db.get_value("Account", filters, order_by="lft desc"),
			"account_type": "Tax",
		}
		return frappe.get_doc(account).insert(ignore_permissions=True).name

	def set_shop(self, **values):
		self.addCleanup(service.bump_tax_caches)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		for fieldname, value in values.items():
			frappe.db.set_single_value("Commera Settings", fieldname, value)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		service.bump_tax_caches()

	def make_template(self, rate: float, included: int) -> str:
		row = {
			"charge_type": "On Net Total",
			"account_head": self.tax_account,
			"description": "VAT",
			"rate": rate,
			"included_in_print_rate": included,
		}
		template = {
			"doctype": "Sales Taxes and Charges Template",
			"title": f"ZZ Sales {frappe.generate_hash(length=6)}",
			"company": self.company,
			"taxes": [row],
		}
		return frappe.get_doc(template).insert(ignore_permissions=True).name

	def give_own_rate(self, item_code: str, rate: float, **row):
		template = {
			"doctype": "Item Tax Template",
			"title": f"ZZ {rate} {frappe.generate_hash(length=6)}",
			"company": self.company,
			"taxes": [{"tax_type": self.tax_account, "tax_rate": rate}],
		}
		item = frappe.get_doc("Item", item_code)
		name = frappe.get_doc(template).insert(ignore_permissions=True).name
		item.append("taxes", {"item_tax_template": name, **row})
		item.save(ignore_permissions=True)

	def make_free_from(self, net: float, *, touching=False, offered=1, **fields) -> str:
		"""A rule that charges below `net` and nothing from there on, offered as an option of the shop."""
		rule = frappe.new_doc("Shipping Rule")
		rule.update(
			{
				"label": f"ZZ Free {frappe.generate_hash(length=6)}",
				"shipping_rule_type": "Selling",
				"calculate_based_on": "Net Total",
				"company": self.company,
				"account": get_account(root_type="Income"),
				"cost_center": frappe.get_cached_value("Company", self.company, "cost_center"),
				"custom_offer_in_shop": offered,
				**fields,
			}
		)
		if rule.calculate_based_on == "Net Total":
			below = net if touching else flt(net - 0.01, 2)
			rule.append("conditions", {"from_value": 0, "to_value": below, "shipping_amount": CHARGE})
			rule.append("conditions", {"from_value": net, "to_value": 0, "shipping_amount": 0})
		else:
			rows = (
				("Standard", 0, net if touching else flt(net - 0.01, 2), CHARGE),
				("Free", net, 9999999, 0),
			)
			for group, low, high, charge in rows:
				rule.append(
					"condition_multiple_constraints",
					{
						"condition_group": group,
						"constraint_type": "Price",
						"min_value": low,
						"max_value": high,
						"shipping_amount": charge,
					},
				)
		rule.insert(ignore_permissions=True)
		get_enabled_services.clear_cache()
		return rule.name

	def make_cart(self, *amounts, reduced=(), **fields):
		cart = frappe.new_doc("Quotation")
		cart.update(
			{
				"quotation_to": "Customer",
				"company": self.company,
				"order_type": "Shopping Cart",
				"currency": self.currency,
				"price_list_currency": self.currency,
				"conversion_rate": 1,
				"plc_conversion_rate": 1,
				"apply_discount_on": "Grand Total",
				**fields,
			}
		)
		rows = [(self.item, amount) for amount in amounts] + [(self.reduced, amount) for amount in reduced]
		for item_code, amount in rows:
			own = frappe.db.get_value("Item Tax", {"parent": item_code}, "item_tax_template")
			cart.append("items", {"item_code": item_code, "qty": 1, "rate": amount, "item_tax_template": own})
		set_tax_template(cart, self.template)
		cart.run_method("calculate_taxes_and_totals")
		return cart

	def round_each_line(self):
		"""ERPNext's own setting: the tax of each line is rounded, and the cents lost are not carried over."""
		before = frappe.db.get_single_value("Accounts Settings", "round_row_wise_tax")
		self.addCleanup(frappe.db.set_single_value, "Accounts Settings", "round_row_wise_tax", before)
		frappe.db.set_single_value("Accounts Settings", "round_row_wise_tax", 1)

	def assert_free(self, cart, promised=100):
		read = free_delivery.get_cart_free_delivery(cart)
		self.assertEqual(read, {"free_delivery_above": promised, "free_delivery_shortfall": 0})
		self.assertEqual(cart_delivery.get_prices(cart), [0])

	def assert_charged(self, cart, missing: float, promised=100):
		read = free_delivery.get_cart_free_delivery(cart)
		self.assertEqual(read, {"free_delivery_above": promised, "free_delivery_shortfall": missing})
		self.assertGreaterEqual(min(cart_delivery.get_prices(cart)), CHARGE)


class TestThePromisedSumIsEnough(ShopWithRules):
	def promise(self) -> float | None:
		return free_delivery.get_product_threshold(self.currency)

	def test_one_line_of_the_sum(self):
		self.make_free_from(92.51)

		self.assertEqual(self.promise(), 100)
		self.assert_free(self.make_cart(100))
		self.assert_charged(self.make_cart(99.95), 0.05)

	def test_lines_that_lose_a_cent_each(self):
		"""Eight lines of 12.50 make CHF 100.00, and 92.48 before tax: below the rule's 92.50."""
		self.make_free_from(92.5)
		self.round_each_line()

		cart = self.make_cart(*[12.5] * 8)

		self.assertEqual((cart.total, cart.base_net_total), (100, 92.48))
		self.assert_free(cart)
		self.assert_charged(self.make_cart(*[12.5] * 7, 12.45), 0.05)

	def test_a_rule_already_saved_a_cent_too_high_is_kept_as_well(self):
		self.make_free_from(92.51)
		self.round_each_line()

		cart = self.make_cart(50, 50)

		self.assertEqual((cart.total, cart.base_net_total), (100, 92.5))
		self.assert_free(cart)

	def test_a_cart_at_two_rates(self):
		self.make_free_from(92.5)

		# Alone, goods at the reduced rate reach 92.50 before tax with 94.90: beside others they do not.
		self.assertEqual(self.promise(), 100)
		self.assert_free(self.make_cart(60, reduced=[40]))
		self.assert_charged(self.make_cart(60, reduced=[34.95]), 5.05)

	def test_many_ways_to_split_the_sum(self):
		self.make_free_from(92.5)
		self.round_each_line()
		splits = (
			([33.35, 33.35, 33.3], []),
			([0.05] * 20, [99]),
			([12.45] * 4, [12.55] * 4),
			([7.15] * 6, [57.1]),
			([], [12.5] * 8),
		)
		for normal, reduced in splits:
			with self.subTest(normal=normal, reduced=reduced):
				self.assert_free(self.make_cart(*normal, reduced=reduced))

	def test_the_sum_is_read_after_the_discount(self):
		self.make_free_from(92.5)
		self.round_each_line()

		self.assert_free(self.make_cart(*[13.75] * 8, discount_amount=10))
		self.assert_charged(self.make_cart(*[13.75] * 8, discount_amount=10.05), 0.05)

	def test_a_gift_card_pays_the_goods_and_makes_them_worth_no_less(self):
		self.make_free_from(92.5)
		card = shown_total.CARD_PART

		self.assert_free(self.make_cart(100, discount_amount=30, **{card: 30}))
		self.assert_free(self.make_cart(100, discount_amount=100, **{card: 100}))
		# Beside a real discount, which does make them worth less.
		self.assert_free(self.make_cart(110, discount_amount=40, **{card: 30}))
		self.assert_charged(self.make_cart(109.95, discount_amount=40, **{card: 30}), 0.05)
		before_tax = {"apply_discount_on": "Net Total", "discount_amount": 27.75, card: 27.75}
		self.assert_free(self.make_cart(100, **before_tax))

	def test_what_is_made_from_an_order_reads_its_gift_card(self):
		order = self.lay_order(discount=30, card=30)
		cart = self.make_cart(100, discount_amount=30)

		self.assertEqual(shown_total.get_shown_goods(cart), 70)
		for doctype, link in (("Sales Invoice", "sales_order"), ("Delivery Note", "against_sales_order")):
			with self.subTest(doctype=doctype):
				self.assertTrue(frappe.get_meta(f"{doctype} Item").has_field(link))
				made = frappe._dict(cart.as_dict(), doctype=doctype)
				made["items"] = [frappe._dict({link: order})]
				self.assertEqual(shown_total.get_shown_goods(made), 100)

	def test_an_invoice_carries_its_part_of_the_card(self):
		"""Half of an order, or two orders at once: ERPNext shares their discounts out and writes them before tax."""
		both, neither = self.lay_order(discount=50, card=30), self.lay_order(discount=0, card=0)
		cases = ((50, 23.13, (both,), 40), (118, 46.25, (both, neither), 98))
		for goods, discount, orders, shown in cases:
			with self.subTest(goods=goods):
				made = self.make_cart(
					goods, apply_discount_on="Net Total", discount_amount=discount
				).as_dict()
				made.update(
					doctype="Sales Invoice", items=[frappe._dict(sales_order=name) for name in orders]
				)
				self.assertAlmostEqual(shown_total.get_shown_goods(made), shown, delta=0.01)

	def test_a_discount_added_on_the_invoice_is_not_the_cards(self):
		order = self.lay_order(discount=30, card=30)
		made = self.make_cart(110, discount_amount=50).as_dict()
		made.update(doctype="Sales Invoice", items=[frappe._dict(sales_order=order)])

		self.assertEqual(shown_total.get_shown_goods(made), 90)

	def lay_order(self, discount: float, card: float) -> str:
		order = frappe.new_doc("Sales Order")
		order.update({"company": self.company, "discount_amount": discount, shown_total.CARD_PART: card})
		order.name = f"ZZ-{frappe.generate_hash(length=8)}"
		order.db_insert()
		return order.name

	def test_a_rate_no_buyer_of_the_shop_pays_does_not_move_the_sum(self):
		self.make_free_from(92.5)
		category = frappe.get_doc(
			{"doctype": "Tax Category", "title": f"ZZ {frappe.generate_hash(length=6)}"}
		)
		category.insert(ignore_permissions=True)
		self.give_own_rate(self.item, 19, tax_category=category.name)
		self.give_own_rate(self.item, 21, valid_from="2020-01-01")
		self.give_own_rate(self.item, NORMAL, valid_from="2024-01-01")
		service.bump_tax_caches()

		self.assertEqual(self.promise(), 100)

	def test_a_cart_is_judged_by_its_own_tax_whoever_computes_it(self):
		"""The order is made by the site and the invoice at the desk: neither has the buyer's session, nor their market."""
		self.make_free_from(92.5)
		cart = self.make_cart(110.1)
		short = self.make_cart(110.05)
		for doc in (cart, short):
			set_tax_template(doc, self.make_template(19, 1))
			doc.run_method("calculate_taxes_and_totals")

		for ratio in (1, 1.081, 1.3):
			with patch.object(shown_total, "get_shop_ratio", return_value=ratio):
				self.assert_free(cart, 110.1)
				self.assert_charged(short, 0.05, 110.1)

	def test_a_line_that_asks_more_than_the_sum_frees_nothing_by_the_sum_alone(self):
		"""From 92.50 and up to 5 kg: free. Ten kilos that make 92.50 stay on the line that ends there."""
		rows = [
			("Below", "Price", 0, 92.5, 9),
			("Light", "Price", 92.5, 9999, 0),
			("Light", "Weight", 0, 5, 0),
		]
		keys = ("condition_group", "constraint_type", "min_value", "max_value", "shipping_amount")
		rows = [frappe._dict(zip(keys, row, strict=True)) for row in rows]
		rule = frappe._dict(calculate_based_on=CONSTRAINTS, condition_multiple_constraints=rows)

		self.assertFalse(shown_total.starts_free_at(rule, 92.5))
		self.assertTrue(
			shown_total.starts_free_at(frappe._dict(rule, condition_multiple_constraints=rows[:2]), 92.5)
		)

	def test_two_prices_of_an_option_that_meet_at_the_sum(self):
		"""Typed in the ERP: Commera's own screen leaves a cent between them."""
		below = frappe._dict(from_value=0, to_value=92.5, shipping_amount=9, free_shipping=0)
		free = frappe._dict(from_value=92.5, to_value=0, shipping_amount=0, free_shipping=1)

		self.assertIs(get_covering_band([below, free], 92.5), free)
		self.assertIs(get_covering_band([below, free], 92.49), below)
		cheaper = frappe._dict(free, shipping_amount=4, free_shipping=0)
		self.assertIs(get_covering_band([below, cheaper], 92.5), cheaper)

	def test_a_sum_that_ends_a_line_and_starts_the_free_one_is_free(self):
		"""« 0 to 100: 9 » then « from 100: nothing », as a merchant types them in the ERP."""
		self.make_free_from(92.51, touching=True)

		self.assert_free(self.make_cart(100))

	def test_a_line_ticked_free_costs_nothing_whatever_amount_was_left_in_it(self):
		rule = frappe.get_doc("Shipping Rule", self.make_free_from(92.5))
		rule.conditions[1].update({"free_shipping": 1, "shipping_amount": 5})
		rule.save(ignore_permissions=True)

		self.assert_free(self.make_cart(100))

	@unittest.skipUnless(HAS_CONSTRAINTS, "weight, size and price brackets are our ERPNext fork's")
	def test_a_rule_of_brackets(self):
		units = {"weight_uom": "Kg", "dimensions_uom": "Centimeter", "calculate_based_on": CONSTRAINTS}
		self.make_free_from(92.51, touching=True, **units)
		self.round_each_line()

		self.assertEqual(self.promise(), 100)
		self.assert_free(self.make_cart(50, 50))
		self.assert_charged(self.make_cart(50, 49.95), 0.05)

	def test_a_cart_in_another_currency(self):
		self.make_free_from(92.5)
		self.round_each_line()
		other = "EUR" if self.currency != "EUR" else "USD"
		with patch.object(free_delivery, "get_exchange_rate", return_value=0.94):
			promised = free_delivery.get_product_threshold(other)
		lines = [flt(promised / 8, 2)] * 7
		lines.append(flt(promised - sum(lines), 2))

		cart = self.make_cart(*lines, currency=other, conversion_rate=0.94)

		self.assertEqual(flt(cart.total, 2), promised)
		self.assert_free(cart, promised)


class TestTheRuleOfTheStore(ShopWithRules):
	"""With no option chosen, ERPNext itself writes the charge of the store's rule on the cart and on the order."""

	def get_charge(self, cart, rule: str) -> float:
		cart.shipping_rule = rule
		cart.run_method("calculate_taxes_and_totals")
		return sum(row.tax_amount for row in cart.taxes if row.charge_type == "Actual")

	def test_the_charge_written_on_the_cart_keeps_the_promise(self):
		rule = self.make_free_from(92.5, offered=0)
		self.set_shop(shipping_rule=rule)
		self.round_each_line()

		cart = self.make_cart(*[12.5] * 8)
		self.assertEqual(free_delivery.get_cart_free_delivery(cart)["free_delivery_shortfall"], 0)
		self.assertEqual(self.get_charge(cart, rule), 0)
		self.assertEqual(cart.base_net_total, 92.48)

		self.assertGreaterEqual(self.get_charge(self.make_cart(*[12.5] * 7, 12.45), rule), CHARGE)

	def test_a_gift_card_does_not_bring_the_charge_back(self):
		rule = self.make_free_from(92.5, offered=0)
		self.set_shop(shipping_rule=rule)
		before_tax = {"apply_discount_on": "Net Total", "discount_amount": 9.25}
		cases = (
			("a part of the goods", 30, 100, {}),
			("all of them", 500, 100, {}),
			("beside a discount before tax", 30, 110, before_tax),
		)
		for name, balance, goods, discount in cases:
			with self.subTest(name):
				card = make_card(balance).name
				cart = self.make_cart(goods, custom_gift_card=card, shipping_rule=rule, **discount)

				self.assertTrue(apply_gift_card(cart))

				taken = min(balance, 100)
				self.assertAlmostEqual(cart.grand_total, 100 - taken, delta=0.011)
				self.assertAlmostEqual(cart.custom_gift_card_amount, taken, delta=0.011)
				self.assertEqual(sum(row.tax_amount for row in cart.taxes if row.charge_type == "Actual"), 0)

	def test_any_other_rule_is_applied_as_erpnext_does(self):
		"""A document of the desk, with a rule that is not the store's: nothing changes for it."""
		rule = self.make_free_from(92.5)
		self.round_each_line()

		self.assertGreaterEqual(self.get_charge(self.make_cart(*[12.5] * 8), rule), CHARGE)


class TestARuleThatIsGone(ShopWithRules):
	"""The list of options is kept an hour: a rule it still names may have been deleted since."""

	def setUp(self):
		super().setUp()
		self.gone = {"name": "ZZ gone", "title": "ZZ gone", "custom_shipping_rule": "ZZ rule nobody has"}

	def offer(self, *services):
		self.enterContext(patch.object(free_delivery, "get_enabled_services", return_value=list(services)))

	def test_the_cart_and_the_page_stand_and_promise_nothing(self):
		self.offer(self.gone)
		shown = len(frappe.local.message_log)

		self.assertEqual(free_delivery.get_cart_free_delivery(self.make_cart(50)), free_delivery.NOTHING)
		self.assertIsNone(free_delivery.get_product_threshold(self.currency))

		self.assertEqual(len(frappe.local.message_log), shown)

	def test_the_other_options_keep_their_promise(self):
		rule = self.make_free_from(92.5)
		self.offer(self.gone, {**self.gone, "custom_shipping_rule": rule})

		self.assertEqual(free_delivery.get_product_threshold(self.currency), 100)


class TestAShopThatAddsItsTax(ShopWithRules):
	prices_include_tax = "No"

	def test_the_sum_is_the_rules_own(self):
		self.make_free_from(100)

		self.assertEqual(free_delivery.get_product_threshold(self.currency), 100)
		self.assert_free(self.make_cart(60, reduced=[40]))
		self.assert_charged(self.make_cart(60, reduced=[39.95]), 0.05)

	def test_a_gift_card_pays_the_goods_there_too(self):
		self.make_free_from(100)

		cart = self.make_cart(100, discount_amount=50, **{shown_total.CARD_PART: 50})

		self.assertLess(cart.base_net_total, 60)
		self.assert_free(cart)
		self.assert_charged(self.make_cart(99.95, discount_amount=50, **{shown_total.CARD_PART: 50}), 0.05)


class TestTheSumsOfAShop(unittest.TestCase):
	"""What a merchant types, what the rule keeps before tax, and what the shop then says."""

	def test_the_sum_typed_is_the_sum_said(self):
		for rate in (NORMAL, REDUCED, 3.8, 0):
			ratio = 1 + rate / 100
			for cents in range(5, 60000, 5):
				shown = cents / 100
				net = shown_total.to_net_sum(shown, ratio, 0.05)
				if shown_total.to_shown_sum(net, ratio, 0.05) != shown:
					self.fail(
						f"{shown} at {rate}: {net} is said {shown_total.to_shown_sum(net, ratio, 0.05)}"
					)

	def test_a_round_sum_stays_round_in_a_currency_with_cents(self):
		"""Whatever way the site rounds half a cent: at 20 %, CHF 96.99 is worth exactly 80.825."""
		for method in ROUNDING_METHODS:
			with patch.object(data, "rounded", get_rounding(method)):
				for ratio in (1.081, 1.026, 1.19, 1.2):
					for shown in range(1, 1001):
						net = shown_total.to_net_sum(shown, ratio, 0.01)
						said = shown_total.to_shown_sum(net, ratio, 0.01)
						if said != shown:
							self.fail(f"{shown} at {ratio}, {method}: said {said}")

	def test_the_rule_keeps_the_lowest_sum_that_says_it(self):
		self.assertEqual(shown_total.to_net_sum(100, 1.081, 0.05), 92.5)
		self.assertEqual(shown_total.to_net_sum(100, 1.026, 0.05), 97.46)
		self.assertEqual(shown_total.to_net_sum(100, 1.081, 0.01), 92.51)
		self.assertEqual(shown_total.to_net_sum(100, 1, 0.05), 100)

	def test_a_sum_no_coin_can_pay_is_said_at_the_next_one(self):
		net = shown_total.to_net_sum(99.99, 1.081, 0.05)

		self.assertEqual(shown_total.to_shown_sum(net, 1.081, 0.05), 100)


class TestWhatTheMerchantTypes(ShopWithRules):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Shipping Service", self.open, "enabled", 1)
		get_enabled_services.clear_cache()
		self.set_shop(shipping_rule=self.make_free_from(500, offered=0))
		self.merchant = make_user("Commera Admin")

	def save(self, name=None, **values) -> dict:
		with patch.dict(frappe.local.flags, {"in_test": False}), self.set_user(self.merchant):
			return save_shipping_rule_row(name=name, values={"shipping_service": self.open, **values})

	def find(self, screen, **values) -> dict:
		rows = [row for row in screen["rule_rows"] if row["shipping_service"] == self.open]
		return next(row for row in rows if all(row[key] == value for key, value in values.items()))

	def test_the_sum_with_its_tax_is_kept_before_tax(self):
		self.save(shown_from=0, shipping_amount=CHARGE)
		screen = self.save(shown_from=100, shipping_amount=0)

		self.assertTrue(screen["prices_include_tax"])
		self.assertEqual(self.find(screen, shown_from=100)["from_value"], 92.5)
		self.assertEqual(self.find(screen, shown_from=0)["to_value"], 92.49)

	def test_a_cart_of_the_sum_typed_gets_that_price(self):
		self.round_each_line()
		self.save(shown_from=0, shipping_amount=CHARGE)
		self.save(shown_from=100, shipping_amount=0)
		rule = frappe.get_doc(
			"Shipping Rule", frappe.db.get_single_value("Commera Settings", "shipping_rule")
		)
		bands = [band for band in rule.conditions if band.shipping_service == self.open]

		def price(cart) -> float:
			return get_covering_band(bands, get_band_value(rule, get_cart_context(cart))).shipping_amount

		self.assertEqual(price(self.make_cart(*[12.5] * 8)), 0)
		self.assertEqual(price(self.make_cart(*[12.5] * 7, 12.45)), CHARGE)

	def test_a_sum_already_saved_is_shown_and_never_moved_by_another_change(self):
		row = self.find(self.save(from_value=92.51, shipping_amount=5), from_value=92.51)
		self.assertEqual(row["shown_from"], 100)

		screen = self.save(name=row["name"], shown_from=100, shipping_amount=6)

		self.assertEqual(self.find(screen, shipping_amount=6)["from_value"], 92.51)

	def test_a_sum_typed_before_tax_shows_what_the_shop_makes_of_it(self):
		screen = self.save(from_value=100, shipping_amount=0)

		self.assertEqual(self.find(screen, from_value=100)["shown_from"], 108.1)

	def test_an_option_priced_by_a_rule_of_the_erp_says_its_two_sums(self):
		name = self.make_free_from(100)

		with self.set_user(self.merchant):
			options = get_delivery_options()["options"]

		option = next(option for option in options if option["custom_shipping_rule"] == name)
		self.assertEqual(option["free_from"], {"net": 100, "shown": 108.1})
		self.assertIsNone(next(option for option in options if option["name"] == self.open)["free_from"])

	def test_home_counts_a_price_line_as_a_delivery_that_is_set(self):
		"""Home read these rows by attribute and answered an error to the shop that had one (e2e, 2026-12-23)."""
		self.save(shown_from=0, shipping_amount=CHARGE)

		with self.set_user(self.merchant):
			self.assertTrue(has_shipping(frappe.get_single("Commera Settings")))

	def test_the_merchants_trial_reads_the_sum_as_a_buyer_does(self):
		self.save(shown_from=0, shipping_amount=CHARGE)
		self.save(shown_from=100, shipping_amount=0)

		def trial(subtotal) -> float:
			with self.set_user(self.merchant):
				rows = preview_delivery("Switzerland", subtotal)
			title = frappe.db.get_value("Shipping Service", self.open, "title")
			return next(row["amount"] for row in rows if row["title"] == title)

		self.assertEqual((trial(99.95), trial(100)), (CHARGE, 0))


class TestAMerchantWhoAddsTax(TestWhatTheMerchantTypes):
	"""The same screen, in a shop whose prices leave the tax out: the sum typed is the sum kept."""

	prices_include_tax = "No"

	def test_the_sum_with_its_tax_is_kept_before_tax(self):
		screen = self.save(shown_from=99.99, shipping_amount=0)

		self.assertFalse(screen["prices_include_tax"])
		self.assertEqual(self.find(screen, shown_from=99.99)["from_value"], 99.99)

	def test_a_sum_already_saved_is_shown_and_never_moved_by_another_change(self):
		row = self.find(self.save(from_value=92.51, shipping_amount=5), from_value=92.51)

		self.assertEqual(row["shown_from"], 92.51)

	def test_a_sum_typed_before_tax_shows_what_the_shop_makes_of_it(self):
		self.assertEqual(
			self.find(self.save(from_value=100, shipping_amount=0), from_value=100)["shown_from"], 100
		)

	def test_an_option_priced_by_a_rule_of_the_erp_says_its_two_sums(self):
		name = self.make_free_from(100)

		with self.set_user(self.merchant):
			options = get_delivery_options()["options"]

		option = next(option for option in options if option["custom_shipping_rule"] == name)
		self.assertEqual(option["free_from"], {"net": 100, "shown": 100})
