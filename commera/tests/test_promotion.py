# //// Neoffice — added file (no upstream equivalent)
"""The shop list's "On sale" filter and the card mark for the ERPNext Pricing Rules a visitor gets, behind
a rule on the item or its group, with no customer, no cart condition."""

import unittest
from unittest.mock import patch

import erpnext
import frappe
from babel.messages.pofile import read_po
from frappe.utils import add_days, today

from commera import sdk
from commera.builder_blocks import get_card as get_block_card
from commera.builder_themes.cards import get_card as get_builder_card
from commera.localization.market_prices import MarketPrices
from commera.platform.store_config import get_store_company
from commera.sdk import catalog
from commera.shop_themes.render import render_themed_template
from commera.storefront.cache import bump_epochs
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog.product_page import describe_product_page
from commera.webshop_catalog.promotion import get_size_marks

PRODUCT = "Style Attribute Variant"
DOMAINS = ("catalog", "shop", "prices", "stock", "discounts")
ONE_PIECE = {"min_qty": 0, "text": "On sale"}
TEN_PIECES = {"min_qty": 10, "text": "On sale from 10 pieces"}


def render_card(card):
	template = (
		'{% from "components/macros/product_card.html" import product_card with context %}'
		"{{ product_card(product) }}"
	)
	theme = frappe._dict(card_image_fit="Fit", show_vendor=1)
	return render_themed_template(template, {"product": card, "theme": theme, "commera": sdk})


class PromotionCase(IsolatedOnboarding):
	"""Two published products: `self.variant` (a first template) and `self.second` (another one)."""

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.second_template = self.make_item_template()
		self.second_size = self.make_size_item("S", self.second_template)
		self.second = self.make_style_attribute_variant({"S": self.second_size}, self.second_template)
		for page, item_codes in ((self.variant, self.size_item_codes), (self.second, [self.second_size])):
			for item_code in item_codes:
				self.set_price(item_code, 10)
			frappe.db.set_value(PRODUCT, page.name, "is_published", 1)
		# The lists are read by it: a site has products and promotions of its own.
		brand = {"doctype": "Brand", "brand": f"ZZ Promoted {self.suffix}"}
		self.brand = frappe.get_doc(brand).insert(ignore_permissions=True).name
		ours = [self.variant.item_style, self.second_template, *self.size_item_codes, self.second_size]
		frappe.db.set_value("Item", {"name": ["in", ours]}, "brand", self.brand)
		self.refresh()
		self.addCleanup(self.refresh)

	def refresh(self):
		bump_epochs(*DOMAINS, immediate=True)

	def make_rule(self, item_codes=(), item_groups=(), **values):
		"""A selling Pricing Rule giving 10 % off, on the items or the groups named."""
		fields = {
			"doctype": "Pricing Rule",
			"title": f"ZZ Promotion {frappe.generate_hash(length=8)}",
			"apply_on": "Item Group" if item_groups else "Item Code",
			"price_or_product_discount": "Price",
			"selling": 1,
			"currency": erpnext.get_default_currency(),
			"rate_or_discount": "Discount Percentage",
			"discount_percentage": 10,
			"items": [{"item_code": code} for code in item_codes],
			"item_groups": [{"item_group": group} for group in item_groups],
			**values,
		}
		rule = frappe.get_doc(fields).insert(ignore_permissions=True)
		self.refresh()
		return rule

	def drop_rule(self, rule):
		"""A rule that one case of a loop made must not reach the next case."""
		if frappe.db.exists("Pricing Rule", rule.name):
			frappe.delete_doc("Pricing Rule", rule.name, force=True, ignore_permissions=True)
		self.refresh()

	def make_group(self, name, parent, is_group):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"{name} {self.suffix}"
		group.parent_item_group = parent
		group.is_group = is_group
		group.custom_displayname = group.item_group_name
		group.insert()
		return group.name

	def get_on_sale(self, **arguments):
		page = catalog.list_products(on_sale=True, brands=[self.brand], page_size=48, **arguments)
		return {card["id"] for card in page["products"]}

	def get_marks(self):
		"""{page: its `promotion` mark or None} of the plain list read."""
		page = catalog.list_products(brands=[self.brand], page_size=48)
		return {card["id"]: card.get("promotion") for card in page["products"]}


class TestPromotionRules(PromotionCase):
	def test_a_rule_on_an_item_puts_its_page_on_sale(self):
		self.make_rule([self.second_size])

		self.assertEqual(self.get_on_sale(), {self.second.name})
		marks = self.get_marks()
		self.assertEqual(marks[self.second.name], ONE_PIECE)
		self.assertIsNone(marks[self.variant.name])

	def test_a_rule_on_the_template_item_covers_the_pages_of_its_variants(self):
		self.make_rule([self.second_template])

		self.assertEqual(self.get_on_sale(), {self.second.name})

	def test_a_rule_on_an_item_group_covers_the_pages_of_the_group_and_of_its_subgroups(self):
		parent = self.make_group("Promotion parent", self.get_root_group(), 1)
		child = self.make_group("Promotion child", parent, 0)
		for item_code in (self.second_template, self.second_size):
			frappe.db.set_value("Item", item_code, "item_group", child)
		self.make_rule(item_groups=[parent])

		self.assertEqual(self.get_on_sale(), {self.second.name})

	def test_a_quantity_break_is_marked_from_how_many_pieces(self):
		self.make_rule([self.second_size], min_qty=50)
		self.make_rule([self.second_size], min_qty=10)

		self.assertEqual(self.get_on_sale(), {self.second.name})
		self.assertEqual(self.get_marks()[self.second.name], TEN_PIECES)

	def test_a_rule_for_one_piece_beats_a_quantity_break(self):
		self.make_rule([self.second_size], min_qty=10)
		self.make_rule([self.second_size], min_qty=1)

		self.assertEqual(self.get_marks()[self.second.name], ONE_PIECE)

	def make_rank(self, tree) -> str:
		"""A group or a territory a visitor is not in: they get the rules of the one a new customer joins."""
		field = f"{frappe.scrub(tree)}_name"
		return (
			frappe.get_doc({"doctype": tree, field: f"ZZ {self.suffix}"}).insert(ignore_permissions=True).name
		)

	def test_a_rule_that_waits_for_a_customer_or_a_cart_does_not_count(self):
		# ERPNext empties a customer field on save unless `applicable_for` names it.
		conditions = {
			"customer group": {
				"applicable_for": "Customer Group",
				"customer_group": self.make_rank("Customer Group"),
			},
			"territory": {
				"applicable_for": "Territory",
				"territory": self.make_rank("Territory"),
			},
			"cart amount": {"min_amt": 100},
			"price list": {"for_price_list": self.default_price_list},
			"other item": {"apply_rule_on_other": "Item Code", "other_item_code": self.size_item_codes[0]},
		}
		for name, values in conditions.items():
			with self.subTest(name):
				rule = self.make_rule([self.second_size], **values)
				self.addCleanup(self.drop_rule, rule)

				self.assertEqual(self.get_on_sale(), set())
				self.assertIsNone(self.get_marks()[self.second.name])
				self.drop_rule(rule)

	def get_other(self, doctype, name, **filters):
		return frappe.db.get_value(doctype, {"name": ("!=", name or ""), **filters})

	def test_a_price_in_another_currency_or_a_rule_for_another_warehouse_does_not_count(self):
		own = frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")
		currency = self.get_other("Currency", erpnext.get_default_currency())
		conditions = {
			"currency": {"currency": currency, "rate_or_discount": "Rate", "rate": 5},
			"warehouse": {"warehouse": self.get_other("Warehouse", own, is_group=0)},
		}
		for name, values in conditions.items():
			with self.subTest(name):
				rule = self.make_rule([self.second_size], **values)
				self.addCleanup(self.drop_rule, rule)

				self.assertEqual(self.get_on_sale(), set())
				self.drop_rule(rule)

	def test_a_share_counts_whatever_the_currency_of_its_rule_as_in_the_cart(self):
		# ERPNext compares the currency of a rule for a price or an amount added, never for a share taken off.
		self.make_rule(
			[self.second_size], currency=self.get_other("Currency", erpnext.get_default_currency())
		)

		self.assertEqual(self.get_on_sale(), {self.second.name})
		rates, _compare_at = MarketPrices.current().get_shown_rates([self.second_size])
		self.assertEqual(rates, {self.second_size: 9})

	def test_a_rule_for_another_company_does_not_count_and_one_for_the_shop_company_does(self):
		company = get_store_company()
		self.make_rule([self.second_size], company=company)
		self.assertEqual(self.get_on_sale(), {self.second.name})

		with patch("commera.platform.store_config.get_store_company", return_value=f"Not {company}"):
			self.refresh()
			self.assertEqual(self.get_on_sale(), set())

	def test_a_rule_without_a_discount_does_not_count(self):
		self.make_rule([self.second_size], discount_percentage=0)

		self.assertEqual(self.get_on_sale(), set())

	def test_a_rule_that_is_off_or_out_of_date_does_not_count(self):
		rules = {
			"disabled": {"disable": 1},
			"ended": {"valid_from": add_days(today(), -9), "valid_upto": add_days(today(), -1)},
			"not started": {"valid_from": add_days(today(), 1)},
			"for buying": {"selling": 0, "buying": 1},
		}
		for name, values in rules.items():
			with self.subTest(name):
				rule = self.make_rule([self.second_size], **values)
				self.addCleanup(self.drop_rule, rule)

				self.assertEqual(self.get_on_sale(), set())
				self.drop_rule(rule)

	def test_a_rule_running_today_counts(self):
		self.make_rule([self.second_size], valid_from=add_days(today(), -1), valid_upto=add_days(today(), 1))

		self.assertEqual(self.get_on_sale(), {self.second.name})

	def test_a_rule_made_after_a_read_shows_at_the_next_read(self):
		self.assertEqual(self.get_on_sale(), set())

		self.make_rule([self.second_size])

		self.assertEqual(self.get_on_sale(), {self.second.name})

	def test_a_text_search_narrowed_to_what_is_on_sale_keeps_the_pages_with_a_rule(self):
		self.make_rule([self.second_size])

		page = catalog.search("Colour", on_sale=True, page_size=48)

		self.assertEqual({card["id"] for card in page["products"]}, {self.second.name})

	def test_a_list_read_asks_for_the_pricing_rules_as_often_whatever_the_number_of_cards(self):
		read = frappe.db.sql

		def count(item_codes):
			rule, rule_queries = self.make_rule(item_codes), []

			def spy(query, *args, **kwargs):
				if "`tabPricing Rule`" in str(query):
					rule_queries.append(query)
				return read(query, *args, **kwargs)

			with patch.object(frappe.db, "sql", spy):
				cards = self.get_marks()

			# In a whole run the list also holds what other tests published: more cards, still as many reads.
			self.assertLessEqual({self.variant.name, self.second.name}, set(cards))
			self.drop_rule(rule)
			return len(rule_queries)

		# ERPNext is asked once what a rule gives to the items it finds the same way (shown_prices.py).
		# Once more for the products of several sizes, whose cards say if the sizes differ (card_marks.py).
		self.assertEqual(count(self.size_item_codes), count([self.second_size, *self.size_item_codes]))

	def test_a_rule_switched_off_in_the_same_request_is_gone_at_the_next_read(self):
		rule = self.make_rule([self.second_size])
		self.assertTrue(self.get_marks()[self.second.name])

		rule.disable = 1
		rule.save(ignore_permissions=True)

		self.assertIsNone(self.get_marks()[self.second.name])


class TestPromotionBadge(PromotionCase):
	def setUp(self):
		super().setUp()
		# A card with no stock says "Sold out" first: both pages need some.
		for item_code in (*self.size_item_codes, self.second_size):
			frappe.get_doc(
				{"doctype": "Bin", "item_code": item_code, "warehouse": self.warehouse, "actual_qty": 5}
			).insert(ignore_permissions=True)
		self.refresh()

	def get_card(self, page):
		cards = catalog.list_products(brands=[self.brand], page_size=48)["products"]
		return next(card for card in cards if card["id"] == page.name)

	def test_the_card_of_a_promoted_product_says_what_it_saves(self):
		self.make_rule([self.second_size])

		html = render_card(self.get_card(self.second))

		self.assertIn("\u221210%", html)
		self.assertNotIn("pieces", html)

	def test_the_card_of_a_quantity_break_says_from_how_many_pieces(self):
		self.make_rule([self.second_size], min_qty=10)

		self.assertIn("On sale from 10 pieces", render_card(self.get_card(self.second)))

	def test_the_card_of_a_product_with_no_rule_says_nothing(self):
		self.make_rule([self.second_size])

		html = render_card(self.get_card(self.variant))

		self.assertNotIn("On sale", html)
		self.assertNotIn("\u221210%", html)

	def test_a_card_says_from_which_price_and_up_to_what_when_its_sizes_differ(self):
		small, large = self.size_item_codes
		cases = {
			"the same price": (10, None, None, None),
			"a large one costs more": (15, None, "from {0}", None),
			"a small one is on sale": (15, [small], "from {0}", "up to \u221210%"),
			"the large one alone is on sale": (15, [large], "from {0}", "up to \u221210%"),
			"every one saves as much": (15, [small, large], "from {0}", None),
		}
		for case, (price, on_sale, price_from, top_saving) in cases.items():
			with self.subTest(case):
				frappe.db.set_value("Item Price", {"item_code": large}, "price_list_rate", price)
				rule = self.make_rule(on_sale) if on_sale else None
				self.refresh()
				card = self.get_card(self.variant)
				self.assertEqual((card.get("price_from"), card.get("top_saving")), (price_from, top_saving))
				html = render_card(card)
				self.assertEqual("from " in html, bool(price_from))
				self.assertEqual("up to" in html, bool(top_saving))
				if rule:
					self.drop_rule(rule)

	def test_the_page_says_of_each_size_what_the_card_says(self):
		small, large = self.size_item_codes
		self.make_rule([large], min_qty=10)

		product = catalog.get_product(self.variant.route)

		self.assertEqual(describe_product_page(product)["promotions"], {large: TEN_PIECES})
		self.assertEqual(self.get_card(self.variant)["promotion"], TEN_PIECES)

	def test_the_page_writes_it_beside_the_price_of_the_size_it_is_for(self):
		small, large = self.size_item_codes
		for item_codes in ([small], [large], []):
			with self.subTest(item_codes):
				rule = self.make_rule(item_codes, min_qty=10) if item_codes else None
				html = render_section(catalog.get_product(self.variant.route))
				self.assertEqual(html.count("On sale from 10 pieces"), len(item_codes))
				if rule:
					self.drop_rule(rule)

	def test_a_price_the_shop_hides_is_not_said_otherwise(self):
		self.make_rule([self.size_item_codes[0]], min_qty=10)

		with patch("commera.guest_gates.hides_prices", return_value=True):
			page, card = catalog.get_product(self.variant.route), self.get_card(self.variant)
			self.assertNotIn("On sale", render_section(page))

		self.assertFalse({"price_from", "top_saving", "promotion"} & card.keys())

	def test_a_rule_on_the_model_or_its_group_reaches_every_size(self):
		small, large = self.size_item_codes
		template, group = frappe.db.get_value("Item", small, ["variant_of", "item_group"])
		for reached in ({"item_codes": [template]}, {"item_groups": [group]}):
			with self.subTest(reached):
				rule = self.make_rule(**reached, min_qty=10)
				self.assertEqual(get_size_marks([small, large]), {small: TEN_PIECES, large: TEN_PIECES})
				self.drop_rule(rule)


class TestPromotionPillTranslation(unittest.TestCase):
	def test_the_quantity_break_pill_is_translated_in_every_language_of_the_shop(self):
		for lang in ("fr", "de", "it"):
			with self.subTest(lang), open(frappe.get_app_path("commera", "locale", f"{lang}.po"), "rb") as po:
				catalogue = read_po(po)
				for pill in ("On sale from {0} pieces", "up to \u2212{0}%"):
					message = catalogue.get(pill)
					self.assertTrue(message and message.string, f"{lang}.po does not translate {pill}")
					self.assertIn("{0}", message.string)


class TestPromotionBuilderCard(unittest.TestCase):
	def test_a_card_a_rule_discounts_is_on_sale_on_a_builder_page(self):
		card = {
			"title": "Parka",
			"handle": "parka",
			"image": None,
			"hover_image": None,
			"vendor": None,
			"color": None,
			"price": 45,
			"currency": "CHF",
			"compare_at_price": None,
			"available": True,
			"rating": {"average": 0, "count": 0},
		}

		self.assertFalse(get_builder_card(card)["is_on_sale"])
		self.assertEqual(get_builder_card(card)["price"].find("from "), -1)
		differ = {"price_from": "from {0}", "top_saving": "up to \u221220%"}
		self.assertTrue(get_builder_card({**card, **differ})["price"].startswith("from "))
		block = get_block_card({**card, **differ, "unit": None})
		self.assertTrue(block["price_html"].startswith("from "))
		self.assertEqual(block["saving"], differ["top_saving"])
		self.assertTrue(get_builder_card({**card, "promotion": ONE_PIECE})["is_on_sale"])


class TestPromotionStandardCard(unittest.TestCase):
	"""The card of the standard theme (the Summer theme it replaces is gone), made of a card by hand."""

	def render_card(self, **values):
		return render_card(
			{
				"handle": "parka",
				"image": None,
				"hover_image": None,
				"vendor": "",
				"title": "Parka",
				"color": "",
				"price": 45,
				"currency": "CHF",
				"compare_at_price": None,
				"available": True,
				"rating": {"average": 0, "count": 0},
				**values,
			}
		)

	def test_the_card_says_a_rule_discounts_it(self):
		self.assertIn("On sale from 10 pieces", self.render_card(promotion=TEN_PIECES))
		self.assertIn("On sale", self.render_card(promotion=ONE_PIECE))
		self.assertNotIn("On sale", self.render_card())

	def test_the_percentage_of_a_compare_price_comes_before_a_rule(self):
		html = self.render_card(compare_at_price=60, promotion=ONE_PIECE)

		self.assertIn("25%", html)
		self.assertNotIn("On sale", html)
