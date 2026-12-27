# //// Neoffice — added file (no upstream equivalent)

# What another app books for a day (a class, a room, a tent): « Book » leads to its page, on the card and on the product page, and no cart
# takes it. A visitor reads both. It went to the payment with a delivery address and no day (2026-12-26).

from unittest.mock import patch

import frappe
from bs4 import BeautifulSoup

from commera import booked_items, guest_gates
from commera.merchant_feed_shop import ShopFeed
from commera.tests.test_card_buttons import DrawnCardCase
from commera.tests.test_merchant_feed_rules import FeedRulesCase
from commera.tests.test_product_page import PageCase
from commera.tests.test_webshop_storefront_pages import render_section

HOOK = "commera_booked_items"
CONTACT = {"email": "studio@example.test", "phone": None, "page": None}


class OtherApp:
	"""The hook answered by an app that books `self.booked`; every other hook keeps its own answer."""

	def books(self, booked: dict):
		self.asked = []

		def answer(item_codes):
			self.asked.append(item_codes)
			return {code: address for code, address in booked.items() if code in item_codes}

		hooks, attrs = frappe.get_hooks, frappe.get_attr
		here = "commera.tests.test_booked_items.answer"
		self.enterContext(
			patch(
				"frappe.get_hooks",
				lambda name=None, *a, **k: [here] if name == HOOK else hooks(name, *a, **k),
			)
		)
		self.enterContext(patch("frappe.get_attr", lambda path: answer if path == here else attrs(path)))


class TestTheCard(OtherApp, DrawnCardCase):
	def test_a_class_is_booked_from_its_card(self):
		self.keep_one_size()
		self.books({self.second: "/book?item=YOGA"})
		card = self.draw()

		button = card.select_one("a.card-button")
		self.assertEqual((button["href"], button["data-action"]), ("/book?item=YOGA", "book"))
		self.assertIn(self.get_card()["title"], button["aria-label"])
		self.assertIsNone(card.select_one(".card-state"), "a class is on no shelf")
		self.assertEqual(card.select("button.card-button"), [])

	def test_the_switch_of_the_cart_leaves_book(self):
		self.keep_one_size()
		self.books({self.second: "/book?item=YOGA"})
		self.theme.show_card_cart = 0

		self.assertEqual(self.get_button()["data-action"], "book")

	def test_a_site_that_takes_no_booking_offers_no_cart_either(self):
		self.keep_one_size()
		self.books({self.second: ""})

		self.assertNotIn("action", self.get_card())
		self.assertIsNone(self.draw().select_one(".card-buy"))

	def test_a_shop_that_only_shows_its_products_still_leads_to_the_booking(self):
		self.keep_one_size()
		self.books({self.second: "/book?item=YOGA"})
		with patch.object(guest_gates, "takes_no_order", return_value=True):
			self.assertEqual(self.get_card()["action"], "book")
		with patch.object(guest_gates, "hides_prices", return_value=True):
			self.assertNotIn("action", self.get_card())

	def test_the_products_beside_it_are_bought_as_before(self):
		self.keep_one_size()
		self.books({"ANOTHER": "/book?item=ANOTHER"})

		self.assertEqual(self.get_card()["action"], "add")

	def test_a_list_asks_once(self):
		self.books({})
		self.get_card()

		self.assertEqual([sorted(codes) for codes in self.asked], [sorted(self.size_item_codes)])


class TestThePage(OtherApp, PageCase):
	def read(self, product=None):
		product = product or self.get_product(selected_variant_id=self.first)
		settings = {"show_free_delivery": 1, "show_quantity": 1, "show_notify": 1}
		with patch("commera.webshop_catalog.product_page.get_product_threshold", return_value=100.0):
			return BeautifulSoup(render_section(product, **settings), "html.parser")

	def get_ways(self, page):
		return [link["href"] for link in page.select("a.button-primary")]

	def test_a_class_is_booked_from_its_page_and_from_the_bar_of_a_phone(self):
		frappe.db.set_single_value("Commera Settings", "return_period", 30)
		frappe.db.set_single_value("Commera Settings", "custom_delivery_delay", "2 to 4 working days")
		self.forget_settings()
		self.books({code: f"/book?item={code}" for code in self.size_item_codes})
		page = self.read()

		self.assertEqual(self.get_ways(page), [f"/book?item={self.first}"] * 2)
		self.assertEqual(len(page.select("[data-buy-bar] a.button-primary")), 1)
		self.assertIn("28.00", page.get_text())
		for words in (
			"Add to cart",
			"In stock",
			"Free delivery",
			"Delivered to you",
			"Returns within",
			"Shipping",
		):
			self.assertNotIn(words, page.get_text())
		self.assertNotIn("add_to_cart()", str(page))

	def test_the_way_follows_the_size_that_is_chosen(self):
		self.books({code: f"/book?item={code}" for code in self.size_item_codes})
		link = self.read().select_one("a.button-primary")

		self.assertIn("[variant?.id]", link[":href"])
		for code in self.size_item_codes:
			self.assertIn(f"/book?item={code}", link[":href"])

	def test_a_site_that_takes_no_booking_says_whom_to_ask(self):
		self.books(dict.fromkeys(self.size_item_codes, ""))
		with patch.object(booked_items, "get_contact", return_value=CONTACT):
			page = self.read()

		self.assertEqual(self.get_ways(page), [])
		self.assertIn("mailto:studio@example.test", str(page))
		self.assertNotIn("add_to_cart()", str(page))

	def test_a_price_to_ask_for_comes_before_its_day(self):
		self.books(dict.fromkeys(self.size_item_codes, "/book?item=YOGA"))

		for flag in booked_items.SAYS_SOMETHING_ELSE:
			self.assertIsNone(booked_items.describe_booking(self.get_product(**{flag: True})))

	def test_a_product_beside_it_keeps_its_cart(self):
		self.books({"ANOTHER": "/book?item=ANOTHER"})
		page = self.read()

		self.assertIn("add_to_cart()", str(page))
		self.assertIn("Free delivery", page.get_text())


class TestGoogle(OtherApp, FeedRulesCase):
	def test_what_is_booked_for_a_day_is_not_sent_to_google(self):
		name, codes = self.make_product("CLASS", {"M": (80, None)})
		self.books({codes["M"]: "/book?item=CLASS"})
		feed = ShopFeed()
		feed.build()

		self.assertEqual(self.items_of(name), {})
		self.assertIn(name, feed.report["pages"]["left_out"]["booked"])
