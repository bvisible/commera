# //// Neoffice — added file (no upstream equivalent)

# Price on request: an item the merchant flags is published with or without a price, shown as "Price on
# request" with a way to ask, and refused by the cart.

import frappe
from frappe import _

from commera.api.admin.catalog import get_publish_blockers
from commera.card_prices import card_prices_query
from commera.localization.market_prices import MarketPrices
from commera.patches import show_the_price_of_items_priced_since
from commera.sdk import catalog
from commera.sdk.cart import validate_items_for_sale
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.utils import get_product_list
from commera.webshop_catalog.fields import install_fields

NEEDS_A_PRICE = "Add a price before publishing"


class PriceOnRequestCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("price_on_request")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		frappe.db.set_value("Commera Settings", None, "contact_email", "shop@example.test")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.first, self.second = self.size_item_codes

	def flag(self, *item_codes):
		for item_code in item_codes:
			frappe.db.set_value("Item", item_code, "custom_price_on_request", 1)

	def blockers(self):
		return get_publish_blockers([self.variant.name])[self.variant.name]


class TestPublishRule(PriceOnRequestCase):
	def test_without_a_price_a_product_cannot_be_published(self):
		self.assertEqual(self.blockers(), [_(NEEDS_A_PRICE)])

	def test_flagged_sizes_with_no_price_do_not_block(self):
		self.flag(self.first, self.second)

		self.assertEqual(self.blockers(), [])

	def test_one_flagged_size_does_not_excuse_another_without_a_price(self):
		self.flag(self.first)

		self.assertEqual(self.blockers(), [_(NEEDS_A_PRICE)])

	def test_a_priced_size_beside_a_flagged_one_publishes(self):
		self.flag(self.first)
		self.set_price(self.second, 10)

		self.assertEqual(self.blockers(), [])


class TestProductPage(PriceOnRequestCase):
	def get_product(self):
		return catalog.get_product(self.variant.route)

	def test_a_flagged_product_with_no_price_says_so_on_the_page(self):
		self.flag(self.first, self.second)

		product = self.get_product()

		self.assertTrue(product["price_on_request"])
		self.assertEqual([variant["price_on_request"] for variant in product["variants"]], [True, True])
		self.assertEqual(product["contact"]["email"], "shop@example.test")
		self.assertIsNone(product["price"])

	def test_a_flagged_product_is_not_for_sale_in_the_cart_sense(self):
		self.flag(self.first, self.second)

		product = self.get_product()

		self.assertFalse(product["available"])

	def test_the_first_price_of_a_size_flagged_for_want_of_one_shows(self):
		self.flag(self.first)
		self.set_price(self.first, 25)
		self.set_price(self.second, 30)

		product = self.get_product()

		self.assertFalse(product.get("price_on_request"))
		self.assertEqual(product["price"], 25)

	def test_a_priced_size_set_on_request_shows_no_price(self):
		self.set_price(self.first, 25)
		self.set_price(self.second, 30)
		self.flag(self.first)

		product = self.get_product()

		by_size = {variant["id"]: variant for variant in product["variants"]}
		self.assertTrue(by_size[self.first]["price_on_request"])
		self.assertIsNone(by_size[self.first]["price"])
		self.assertEqual(product["price"], 30)

	def test_a_price_in_another_list_leaves_the_size_on_request(self):
		self.flag(self.first)
		price = frappe.new_doc("Item Price")
		price.item_code, price.price_list, price.price_list_rate = (
			self.first,
			self.make_price_list("Reseller"),
			12,
		)
		price.insert()

		self.assertEqual(frappe.db.get_value("Item", self.first, "custom_price_on_request"), 1)

	def test_a_reseller_keeps_the_price_agreed_for_a_size_on_request(self):
		self.set_price(self.first, 25)
		self.flag(self.first)
		shop_prices = MarketPrices.of(None)

		self.assertEqual(shop_prices.get_base_rates([self.first]), ({}, {}))
		own = MarketPrices(
			"primary", False, self.default_price_list, None, shop_prices.currency, personal=True
		)
		self.assertEqual(own.get_base_rates([self.first])[0], {self.first: 25})

	def test_a_product_priced_and_set_on_request_has_no_price_on_its_card(self):
		self.set_price(self.first, 25)
		self.set_price(self.second, 30)
		self.flag(self.first, self.second)

		rows = card_prices_query(None, self.default_price_list, [self.variant.name]).run(as_dict=True)
		card = catalog.get_product_cards(get_product_list(product_list=[self.variant.name]))[0]

		self.assertEqual([row for row in rows if row.effective_price is not None], [])
		self.assertIsNone(card["price"])
		self.assertTrue(card["price_on_request"])

	def test_the_items_priced_before_the_rule_go_on_showing_their_price(self):
		self.set_price(self.first, 25)
		self.flag(self.first, self.second)

		show_the_price_of_items_priced_since.execute()

		flags = [
			frappe.db.get_value("Item", code, "custom_price_on_request") for code in (self.first, self.second)
		]
		self.assertEqual(flags, [0, 1])

	def test_only_the_unpriced_flagged_size_is_on_request(self):
		self.flag(self.first)
		self.set_price(self.second, 30)

		product = self.get_product()

		by_size = {variant["id"]: variant for variant in product["variants"]}
		self.assertTrue(by_size[self.first]["price_on_request"])
		self.assertFalse(by_size[self.second].get("price_on_request"))
		self.assertFalse(product.get("price_on_request"))

	def test_the_product_card_says_it_too(self):
		self.flag(self.first, self.second)
		cards = get_product_list(product_list=[self.variant.name])

		card = catalog.get_product_cards(cards)[0]

		self.assertTrue(card["price_on_request"])
		self.assertIsNone(card["price"])


class TestCart(PriceOnRequestCase):
	def test_the_cart_refuses_an_item_on_request(self):
		self.flag(self.first)

		with self.assertRaises(frappe.ValidationError):
			validate_items_for_sale([{"item_code": self.first, "qty": 1}])
