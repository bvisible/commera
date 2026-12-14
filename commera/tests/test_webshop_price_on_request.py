# //// Neoffice — added file (no upstream equivalent)

# Price on request: an item with no public price that the merchant flags is still published, shown as
# "Price on request" with a way to ask, and refused by the cart. Off without its key.

import frappe
from frappe import _

from commera.api.admin.catalog import get_publish_blockers
from commera.sdk import catalog
from commera.sdk.cart import validate_items_for_sale
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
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

	def test_flagged_sizes_with_no_price_do_not_block_when_the_key_is_on(self):
		self.flag(self.first, self.second)

		with keys_on("price_on_request"):
			self.assertEqual(self.blockers(), [])

	def test_a_flag_means_nothing_when_the_key_is_off(self):
		self.flag(self.first, self.second)

		self.assertEqual(self.blockers(), [_(NEEDS_A_PRICE)])

	def test_one_flagged_size_does_not_excuse_another_without_a_price(self):
		self.flag(self.first)

		with keys_on("price_on_request"):
			self.assertEqual(self.blockers(), [_(NEEDS_A_PRICE)])

	def test_a_priced_size_beside_a_flagged_one_publishes(self):
		self.flag(self.first)
		self.set_price(self.second, 10)

		with keys_on("price_on_request"):
			self.assertEqual(self.blockers(), [])


class TestProductPage(PriceOnRequestCase):
	def get_product(self):
		return catalog.get_product(self.variant.route)

	def test_a_flagged_product_with_no_price_says_so_on_the_page(self):
		self.flag(self.first, self.second)

		with keys_on("price_on_request"):
			product = self.get_product()

		self.assertTrue(product["price_on_request"])
		self.assertEqual([variant["price_on_request"] for variant in product["variants"]], [True, True])
		self.assertEqual(product["contact"]["email"], "shop@example.test")
		self.assertIsNone(product["price"])

	def test_a_flagged_product_is_not_for_sale_in_the_cart_sense(self):
		self.flag(self.first, self.second)

		with keys_on("price_on_request"):
			product = self.get_product()

		self.assertFalse(product["available"])

	def test_the_page_carries_no_trace_when_the_key_is_off(self):
		self.flag(self.first, self.second)

		product = self.get_product()

		self.assertNotIn("price_on_request", product)
		self.assertNotIn("contact", product)
		self.assertTrue(all("price_on_request" not in variant for variant in product["variants"]))

	def test_a_flagged_size_that_has_a_price_shows_its_price(self):
		self.flag(self.first)
		self.set_price(self.first, 25)
		self.set_price(self.second, 30)

		with keys_on("price_on_request"):
			product = self.get_product()

		self.assertFalse(product.get("price_on_request"))
		self.assertEqual(product["price"], 25)

	def test_only_the_unpriced_flagged_size_is_on_request(self):
		self.flag(self.first)
		self.set_price(self.second, 30)

		with keys_on("price_on_request"):
			product = self.get_product()

		by_size = {variant["id"]: variant for variant in product["variants"]}
		self.assertTrue(by_size[self.first]["price_on_request"])
		self.assertFalse(by_size[self.second].get("price_on_request"))
		self.assertFalse(product.get("price_on_request"))

	def test_the_product_card_says_it_too(self):
		self.flag(self.first, self.second)
		cards = get_product_list(product_list=[self.variant.name])

		with keys_on("price_on_request"):
			card = catalog.get_product_cards(cards)[0]

		self.assertTrue(card["price_on_request"])
		self.assertIsNone(card["price"])

	def test_the_card_carries_no_trace_when_the_key_is_off(self):
		self.flag(self.first, self.second)
		cards = get_product_list(product_list=[self.variant.name])

		self.assertNotIn("price_on_request", catalog.get_product_cards(cards)[0])


class TestCart(PriceOnRequestCase):
	def test_the_cart_refuses_an_item_on_request(self):
		self.flag(self.first)

		with keys_on("price_on_request"), self.assertRaises(frappe.ValidationError):
			validate_items_for_sale([{"item_code": self.first, "qty": 1}])
