# //// Neoffice — added file (no upstream equivalent)

# The card as a buyer gets it: one link, a heart and a button beside it; the window where a size is chosen; the products
# seen, which their device names. A visitor reads, then a customer of the portal.

import json
from unittest.mock import patch

import frappe
from bs4 import BeautifulSoup

from commera import guest_gates, sdk
from commera.api.storefront import neo_product_cards as cards_api
from commera.patches import show_the_buttons_of_the_cards
from commera.shop_themes import sections
from commera.shop_themes.doctype.shop_theme.shop_theme import get_theme_context
from commera.shop_themes.render import render_themed_template
from commera.tests.test_card_marks import CardCase
from commera.tests.test_order_access import make_website_user
from commera.tests.test_product_details import ProductDetailPriceTestCase
from commera.webshop_catalog import sold_units

SWITCHES = ("show_card_cart", "show_card_wishlist", "show_card_stock", "show_card_video")
THEME_SETTINGS = "Commera Standard Settings"


def as_reader(user, read):
	frappe.set_user(user)
	frappe.local.request_cache.clear()
	try:
		return read()
	finally:
		frappe.set_user("Administrator")
		frappe.local.request_cache.clear()


class DrawnCardCase(CardCase):
	def setUp(self):
		super().setUp()
		self.theme = frappe._dict(dict.fromkeys(SWITCHES, 1))

	def draw(self, user="Guest", arguments="", **changes):
		macro = '{% from "components/macros/product_card.html" import product_card with context %}'
		card = {**self.get_card(), **changes}
		context = {"product": card, "theme": self.theme, "commera": sdk}
		template = f"{macro}{{{{ product_card(product{arguments}) }}}}"
		html = as_reader(user, lambda: render_themed_template(template, context))
		return BeautifulSoup(html, "html.parser")

	def get_button(self, *args, **kwargs):
		return self.draw(*args, **kwargs).select_one(".card-button")


class TestTheCard(DrawnCardCase):
	def test_one_link_leads_to_the_page_and_holds_no_button(self):
		card = self.draw()

		links = card.select("a[href]")
		self.assertEqual([link["href"] for link in links], [f"/products/{self.variant.route}"])
		self.assertEqual(links[0].get_text(strip=True), self.get_card()["title"])
		self.assertEqual(card.select("a button"), [])
		self.assertEqual(len(card.select("button.card-heart")), 1)

	def test_the_button_says_what_it_does_for_this_product(self):
		several = self.get_button()
		self.assertEqual((several["data-action"], several["@click"]), ("choose", "choose()"))
		self.keep_one_size()
		single = self.get_button()

		self.assertEqual((single["data-action"], single["@click"]), ("add", "add()"))
		self.assertIn(self.get_card()["title"], single["aria-label"])

	def test_a_size_is_chosen_before_its_return_is_awaited(self):
		self.put_in_stock(self.second, 0)
		self.assertEqual(self.get_button()["@click"], "choose()")

		self.keep_one_size()
		self.assertEqual(self.get_button()["@click"], "notify()")

	def test_a_price_on_request_leads_to_the_page_where_it_is_asked(self):
		asked = self.draw(price=None, price_on_request=True, action="ask")

		self.assertEqual(asked.select_one("a.card-button")["href"], f"/products/{self.variant.route}")

	def test_a_shop_that_sells_nothing_here_draws_no_button_and_keeps_the_heart(self):
		with patch.object(guest_gates, "takes_no_order", return_value=True):
			card = self.draw()

		self.assertIsNone(card.select_one(".card-buy"))
		self.assertIsNotNone(card.select_one(".card-heart"))

	def test_each_switch_takes_its_own_part_away(self):
		parts = {
			"show_card_cart": ".card-buy",
			"show_card_wishlist": ".card-heart",
			"show_card_stock": ".card-state",
			"show_card_video": ".card-film",
		}
		for switch, part in parts.items():
			with self.subTest(switch):
				self.theme[switch] = 1
				self.assertIsNotNone(self.draw(has_video=True).select_one(part))
				self.theme[switch] = 0
				self.assertIsNone(self.draw(has_video=True).select_one(part))
				self.theme[switch] = 1

	def test_the_switch_of_the_cart_leaves_the_bell_and_the_price_to_ask(self):
		self.theme.show_card_cart = 0
		self.keep_one_size()
		self.assertIsNone(self.draw().select_one(".card-buy"))

		self.put_in_stock(self.second, 0)
		self.assertEqual(self.get_button()["@click"], "notify()")
		asked = self.draw(price=None, price_on_request=True, action="ask")
		self.assertIsNotNone(asked.select_one("a.card-button"))

	def test_a_sold_out_product_is_never_shown_as_one_for_sale(self):
		self.put_in_stock(self.second, 0)
		self.assertIsNone(self.draw().select_one(".card-badge"))
		self.assertEqual(self.draw().select_one(".card-state").get_text(strip=True), "Sold out")

		self.theme.show_card_stock = 0
		self.assertEqual(self.draw().select_one(".card-badge").get_text(strip=True), "Sold out")

	def test_a_picture_wears_one_mark_and_a_line_says_them_all(self):
		card = self.draw(condition="Second-hand", price=80, compare_at_price=100)

		self.assertEqual([mark.get_text(strip=True) for mark in card.select(".card-badge")], ["Second-hand"])
		marks = [mark.get_text(strip=True) for mark in card.select(".card-line-mark")]
		self.assertEqual(marks, ["Second-hand", "\u221220%"])

	def test_the_words_of_a_product_are_text_never_markup(self):
		words = '<img src=x onerror="alert(1)">'
		card = self.draw(arguments=", quantity=true", summary=words, reference=words, condition=words)

		self.assertEqual(card.select("img[onerror]"), [])

	def test_a_page_with_its_own_mark_leaves_the_heart_out(self):
		self.assertIsNone(self.draw(arguments=", heart=false").select_one(".card-heart"))

	def test_a_customer_finds_his_hearts_and_his_bells_and_only_his(self):
		self.put_in_stock(self.second, 0)
		self.keep_one_size()
		shopper, other = make_website_user(), make_website_user()
		frappe.get_doc(doctype="Commera Wishlist Item", user=shopper, product=self.variant.name).insert()
		row = {"doctype": "OOS Notify Subscription", "user": shopper, "item": self.second, "notified": 0}
		frappe.get_doc(row).insert(ignore_permissions=True)

		for user, marked in ((shopper, True), (other, False), ("Guest", False)):
			with self.subTest(user):
				card = self.draw(user).select_one(".product-card")
				self.assertEqual(
					[card.has_attr(name) for name in ("data-saved", "data-awaited")], [marked] * 2
				)

	def test_a_theme_saved_before_the_switches_shows_everything(self):
		frappe.db.delete("Singles", {"doctype": THEME_SETTINGS, "field": ("in", SWITCHES[:3])})
		frappe.db.set_single_value(THEME_SETTINGS, "show_card_video", 0)

		show_the_buttons_of_the_cards.execute()

		saved = frappe.db.get_singles_dict(THEME_SETTINGS)
		self.assertEqual([int(saved[switch]) for switch in SWITCHES], [1, 1, 1, 0])


class TestTheChoiceOfASize(DrawnCardCase):
	def get_choice(self, handle=None, user="Guest"):
		return as_reader(user, lambda: cards_api.get_choice(handle or self.variant.route))

	def test_it_gives_each_size_with_its_stock_and_nothing_chosen(self):
		choice = self.get_choice()

		codes = [variant["id"] for variant in choice["product"]["variants"]]
		self.assertEqual(sorted(codes), sorted(self.size_item_codes))
		self.assertNotIn("variant_id", choice["product"])
		self.assertEqual(choice["page"]["sizes"][self.second]["stock"]["text"], "In stock")
		self.assertTrue(choice["page"]["sizes"][self.first]["notify"])

	def test_it_carries_no_more_than_the_window_shows(self):
		choice = self.get_choice()

		self.assertEqual(set(choice["product"]), {*cards_api.SHOWN_OF_PRODUCT, "photo"})
		self.assertLessEqual(set(choice["page"]["sizes"][self.first]), set(cards_api.SHOWN_OF_SIZE))

	def test_a_call_without_a_product_is_not_found(self):
		with self.assertRaises(frappe.DoesNotExistError):
			as_reader("Guest", cards_api.get_choice)

	def test_a_page_that_is_not_public_is_not_found(self):
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 0)
		frappe.clear_document_cache("Style Attribute Variant", self.variant.name)

		for handle in (self.variant.route, "no-such-product", ""):
			with self.subTest(handle), self.assertRaises(frappe.DoesNotExistError):
				as_reader("Guest", lambda handle=handle: cards_api.build_choice(handle))

	def test_a_hidden_price_stays_hidden(self):
		with patch.object(guest_gates, "hides_prices", return_value=True):
			product = as_reader("Guest", lambda: cards_api.build_choice(self.variant.route))["product"]

		prices = [product["price"], *(variant["price"] for variant in product["variants"])]
		self.assertEqual(set(prices), {None})
		self.assertEqual({variant["compare_at_price"] for variant in product["variants"]}, {None})

	def test_each_customer_reads_his_own_requests(self):
		shopper, other = make_website_user(), make_website_user()
		row = {"doctype": "OOS Notify Subscription", "user": shopper, "item": self.first, "notified": 0}
		frappe.get_doc(row).insert(ignore_permissions=True)

		for user, awaited in ((shopper, True), (other, False), ("Guest", False)):
			with self.subTest(user):
				size = self.get_choice(user=user)["page"]["sizes"][self.first]
				self.assertEqual(size["awaited"], awaited)


class TestTheProductsSeen(ProductDetailPriceTestCase):
	def setUp(self):
		super().setUp()
		self.first = self.make_priced_variant("SEEN-FIRST", default_rate=20)
		self.last = self.make_priced_variant("SEEN-LAST", default_rate=30)

	def see(self, handles, user="Guest", **kwargs):
		cards = as_reader(user, lambda: cards_api.get_seen(handles, **kwargs))
		return [card["handle"] for card in cards]

	def test_the_last_one_seen_comes_first(self):
		self.assertEqual(self.see([self.last, self.first]), [self.last, self.first])
		self.assertEqual(self.see([self.first, self.last]), [self.first, self.last])
		self.assertEqual(self.see([self.last, self.first], limit=1), [self.last])

	def test_what_the_page_sends_is_a_list_of_addresses_and_nothing_else(self):
		self.assertEqual(self.see(json.dumps([self.last, "no-such-product"])), [self.last])
		for nothing in ("[]", "", "not json", '{"a": 1}', [], [None, ""]):
			with self.subTest(nothing):
				self.assertEqual(self.see(nothing), [])
				self.assertEqual(as_reader("Guest", lambda nothing=nothing: cards_api.draw_seen(nothing)), "")

	def test_a_product_withdrawn_or_gone_leaves_its_place(self):
		page = frappe.db.get_value("Style Attribute Variant", {"route": self.first})
		with patch.object(sold_units, "get_gone_pages", return_value=[page]):
			self.assertEqual(self.see([self.first, self.last]), [self.last])
		frappe.db.set_value("Style Attribute Variant", page, "is_published", 0)
		self.assertEqual(self.see([self.first, self.last]), [self.last])

	def test_they_are_drawn_as_the_cards_of_any_list(self):
		theme = "commera.api.storefront.neo_product_cards.get_shop_theme_settings"
		with patch(theme, return_value=frappe._dict(show_card_wishlist=1)):
			html = as_reader("Guest", lambda: cards_api.draw_seen([self.last, self.first]))

		cards = BeautifulSoup(html, "html.parser").select(".product-card")
		self.assertEqual([card["data-handle"] for card in cards], [self.last, self.first])
		self.assertTrue(all(card.select_one(".card-heart") for card in cards))

	def test_the_section_asks_the_device_and_reads_nothing_itself(self):
		theme_context = get_theme_context("Commera Standard")
		schema = sections.get_section_schema(theme_context["dirs"], "recently_viewed")
		section = sections.get_section(schema, {"id": "seen", "type": "recently_viewed"}, theme_context)

		html = render_themed_template(
			"theme://sections/recently_viewed.html", {"section": section}, theme_name="Commera Standard"
		)

		self.assertIn("seen_products(4)", html)
		self.assertIn("Recently viewed", html)
