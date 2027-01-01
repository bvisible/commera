# //// Neoffice — added file (no upstream equivalent)

# What another app hands over itself (a course opens in an account, a class is given in a room) asks for no delivery: not on its page, in
# the cart, at the checkout, in the letters nor on the order. A filmed course was offered three ways to be delivered (2026-12-28).

from unittest.mock import patch

import frappe
from bs4 import BeautifulSoup
from frappe.tests import IntegrationTestCase

from commera.checkout import charges as cart_charges
from commera.checkout import delivery, review
from commera.commera_b2b import offline
from commera.emails.notifications import get_order_context, get_order_facts, render_customer_email
from commera.neo_cart_charges import has_nothing_to_ship
from commera.orders.print_views import get_order_confirmation_view
from commera.shipping.cart_delivery import describe_cart_delivery
from commera.shipping.free_delivery import NOTHING
from commera.tests.test_admin_customers import make_customer, make_webshop_order
from commera.tests.test_old_shop_promises import make_item
from commera.tests.test_product_page import PageCase
from commera.tests.test_webshop_storefront_pages import render_section

HOOK = "commera_items_not_shipped"
OPENS = "The course opens in your account as soon as the order is paid."
PROMISED = {"free_delivery_above": 100, "free_delivery_shortfall": 20}


class OtherApp:
	"""The hook answered by an app that hands over `handed`, {item: how its buyer gets it}; every other hook keeps its answer."""

	def hands_over(self, handed: dict):
		self.asked = []

		def answer(item_codes):
			self.asked.append(sorted(item_codes))
			return {code: words for code, words in handed.items() if code in item_codes}

		hooks, attrs = frappe.get_hooks, frappe.get_attr
		here = "commera.tests.test_not_shipped.answer"
		self.enterContext(
			patch(
				"frappe.get_hooks",
				lambda name=None, *a, **k: [here] if name == HOOK else hooks(name, *a, **k),
			)
		)
		self.enterContext(patch("frappe.get_attr", lambda path: answer if path == here else attrs(path)))


def fill_cart(*item_codes):
	cart = frappe.new_doc("Quotation")
	for item_code in item_codes:
		cart.append("items", {"item_code": item_code, "qty": 1, "rate": 50})
	cart.shipping_address_name = "ZZ Course Address"
	return cart


class TestTheCart(OtherApp, IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.course, self.shirt = make_item(is_stock_item=0), make_item(is_stock_item=0)

	def test_a_course_alone_has_nothing_to_ship(self):
		self.hands_over({self.course: OPENS})
		cart = fill_cart(self.course)

		self.assertTrue(has_nothing_to_ship(cart))
		self.assertEqual(delivery.get_cart_shipping_options(cart)["options"], [])
		self.assertEqual(describe_cart_delivery(cart, PROMISED), NOTHING)
		rules = {"has_rule_options": True, "get_store_shipping_rule": None}
		with patch.multiple(review, **{name: lambda *a, r=result: r for name, result in rules.items()}):
			review.validate_delivery_available(cart)

	def test_beside_an_article_that_travels_it_leaves_the_delivery(self):
		self.hands_over({self.course: OPENS})

		self.assertFalse(has_nothing_to_ship(fill_cart(self.course, self.shirt)))

	def test_a_course_and_a_gift_card_travel_no_more_than_one_alone(self):
		self.hands_over({self.course: OPENS})
		with patch("commera.commera_loyalty.sales.get_card_items", return_value={self.shirt}):
			self.assertTrue(has_nothing_to_ship(fill_cart(self.course, self.shirt)))
		self.assertEqual(self.asked, [[self.course]], "a gift card is this app's own")

	def test_an_article_that_keeps_a_stock_leaves_by_a_parcel(self):
		"""A book sold with its course: the delivery note is what takes it out of the stock."""
		book = make_item(is_stock_item=1)
		self.hands_over({book: OPENS})

		self.assertFalse(has_nothing_to_ship(fill_cart(book)))

	def test_an_article_no_app_hands_over_is_delivered(self):
		self.hands_over({})

		self.assertFalse(has_nothing_to_ship(fill_cart(self.shirt)))
		self.assertFalse(has_nothing_to_ship(fill_cart()))


class TestTheLetter(OtherApp, IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.course, self.shirt = make_item(is_stock_item=0), make_item(is_stock_item=0)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"

	def write(self, *item_codes) -> tuple[str, dict]:
		order = make_webshop_order(make_customer(), item_codes[0])
		for item_code in item_codes[1:]:
			order.append("items", {**order.items[0].as_dict(), "name": None, "item_code": item_code})
		order.shipping_address = "Rue du Lac 1<br>1003 Lausanne"
		letter = render_customer_email("order_confirmation", get_order_context(order))["html"]
		return letter, get_order_confirmation_view(order)

	def test_it_says_how_the_course_is_opened_and_speaks_of_no_parcel(self):
		self.hands_over({self.course: OPENS})
		letter, sheet = self.write(self.course)

		self.assertIn(OPENS, letter)
		self.assertEqual(sheet["copy"]["intro"], OPENS)
		self.assertIsNone(sheet["doc"]["shipping"])
		self.assertIn("Rue du Lac 1", letter)
		for words in ("tracking details", "Shipping to", "gift card"):
			self.assertNotIn(words, letter)

	def test_an_app_that_says_nothing_leaves_a_plain_sentence(self):
		self.hands_over({self.course: ""})
		letter, sheet = self.write(self.course)

		self.assertIn("We've received your order.", BeautifulSoup(letter, "html.parser").get_text())
		self.assertEqual(sheet["copy"]["intro"], "We've received your order.")
		self.assertNotIn("gift card", letter)

	def test_a_course_and_a_gift_card_say_one_sentence_each(self):
		self.hands_over({self.course: OPENS})
		with patch("commera.commera_loyalty.sales.get_card_items", return_value={self.shirt}):
			_letter, sheet = self.write(self.course, self.shirt)

		self.assertIn(OPENS, sheet["copy"]["intro"])
		self.assertIn("The code of the gift card", sheet["copy"]["intro"])


class TestTheTransfer(OtherApp, IntegrationTestCase):
	"""« Transfer before shipping » was offered for a course: the money is awaited, no parcel is."""

	def setUp(self):
		super().setUp()
		self.course, self.shirt = make_item(is_stock_item=0), make_item(is_stock_item=0)
		self.hands_over({self.course: OPENS})
		self.enterContext(patch.object(offline, "get_method_settings", return_value=None))
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"

	def test_the_checkout_names_it_after_what_is_bought(self):
		for item_code, name in {self.course: "Bank Transfer", self.shirt: "Transfer Before Shipping"}.items():
			cart = fill_cart(item_code)
			self.assertEqual(offline.describe_method(offline.TRANSFER, cart)["title"], name)
		card = {
			offline.describe_method("Stripe", fill_cart(item))["title"] for item in (self.course, self.shirt)
		}
		self.assertEqual(len(card), 1, "a card is a card, whatever is bought")

	def test_a_visitors_cart_is_read_from_its_lines(self):
		"""The checkout reads a visitor's cart as a summary, which has no lines."""
		row = frappe.new_doc("Quotation Item")
		row.update({"parent": "ZZ-CART", "parenttype": "Quotation", "parentfield": "items"})
		row.item_code = self.course
		row.db_insert()
		summary = frappe._dict(name="ZZ-CART", currency="CHF")

		self.assertEqual(offline.describe_method(offline.TRANSFER, summary)["title"], "Bank Transfer")

	def test_the_letter_asks_for_it_without_speaking_of_a_shipping(self):
		said = {}
		for item_code in (self.course, self.shirt):
			order = make_webshop_order(make_customer(), item_code)
			order.custom_ecommerce_payment_mode = offline.TRANSFER
			payment = get_order_facts(order, 50)[0]
			said[item_code] = (payment["title"], payment["detail"])

		self.assertEqual(said[self.course], ("Bank Transfer", "To be paid by bank transfer"))
		self.assertEqual(
			said[self.shirt], ("Transfer Before Shipping", "To be paid by bank transfer before shipping")
		)


class TestThePage(OtherApp, PageCase):
	def read(self):
		frappe.db.set_value("Item", {"name": ["in", self.size_item_codes]}, "is_stock_item", 0)
		frappe.db.set_single_value("Commera Settings", "return_period", 30)
		frappe.db.set_single_value("Commera Settings", "custom_delivery_delay", "2 to 4 working days")
		self.forget_settings()
		settings = {"show_free_delivery": 1, "show_quantity": 1}
		with patch("commera.webshop_catalog.product_page.get_product_threshold", return_value=100.0):
			product = self.get_product(selected_variant_id=self.first)
			return BeautifulSoup(render_section(product, **settings), "html.parser")

	def test_a_course_is_bought_from_its_page_and_promises_no_delivery(self):
		self.hands_over(dict.fromkeys(self.size_item_codes, OPENS))
		page = self.read()

		self.assertIn("add_to_cart()", str(page))
		self.assertIn("28.00", page.get_text())
		self.assertEqual(page.get_text().count(OPENS), 1)
		for words in (
			"Free delivery",
			"Delivered to you",
			"Returns within",
			"Shipping",
			"Delivery and return",
		):
			self.assertNotIn(words, page.get_text())

	def test_a_product_with_one_size_to_carry_keeps_its_promises(self):
		self.hands_over({self.first: OPENS})
		text = self.read().get_text()

		for words in (
			"Free delivery",
			"Delivered to you",
			"Returns within",
			"Shipping calculated at checkout",
		):
			self.assertIn(words, text)
		self.assertNotIn(OPENS, text)
