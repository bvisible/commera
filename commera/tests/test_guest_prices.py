# //// Neoffice — added file (no upstream equivalent)
"""A merchant who hides prices from visitors (« Who Sees The Prices »: signed-in customers) hides them on every surface: grids, product page,
structured data, files for crawlers, feed, search, shared card, Builder blocks. A signed-in customer sees them all."""

import json
import re
from unittest import mock

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera import guest_gates
from commera.api.search import typeahead as legacy_typeahead
from commera.api.storefront.products import get_products, get_wishlist_prices
from commera.api.storefront.search import get_typeahead
from commera.api.utils import get_search_results
from commera.merchant_feed import FEED_PATH
from commera.sdk import catalog
from commera.tests.guest_gate_support import (
	CUSTOMER,
	EVERYONE,
	PRODUCT,
	SIGNED_IN,
	STAFF,
	VISITOR,
	GateCase,
	prints_a_price,
	set_gate,
)
from commera.tests.test_localization import use_storefront_languages

# Pages that show a product, and the files that list the catalogue for crawlers and assistants.
PAGES = ("/products", "/index.md", "/products.md", "/llms.txt", "/llms-full.txt", "/sitemap.xml")
CHEAP_PRICE = 100.0


def shows_a_price(payload) -> bool:
	text = payload if isinstance(payload, str) else json.dumps(payload, default=str)
	return prints_a_price(text)


class TestWhatTakesForAPrice(IntegrationTestCase):
	"""The check that proves a visitor is given no price must not read a date as one, and must still read every price."""

	DATES = (
		"2099-12-31T10:25:04.321000",
		"2099-12-31T10:25:03.210555",
		"2099-12-31 10:25:04.432155",
		"2099-12-31T10:25:04.321000+00:00",
		'{"modified": "2026-12-17 14:32:04.321999"}',
	)
	PRICES = (
		"CHF 4'321.50",
		"4321.50",
		"4,321.50",
		"4 321,50",
		"4\u2019321.50",
		'{"price": 4321.5}',
		"3210.25",
		"<lastmod>2099-12-31T10:25:04.321000</lastmod><span>CHF 4'321.50</span>",
	)

	def test_a_date_is_not_a_price(self):
		for text in self.DATES:
			with self.subTest(text=text):
				self.assertFalse(shows_a_price(text))

	def test_a_price_is_a_price_in_every_notation_and_next_to_a_date(self):
		for text in self.PRICES:
			with self.subTest(text=text):
				self.assertTrue(shows_a_price(text))


class PricesCase(GateCase):
	def setUp(self):
		super().setUp()
		use_storefront_languages(self, "en", published=("en",))
		self.second_page = self.make_second_product()

	def make_second_product(self) -> str:
		"""A cheaper product, so that an order by price differs from the default order."""
		template = self.make_item_template()
		size = self.make_size_item("S", template)
		self.set_price(size, CHEAP_PRICE)
		frappe.get_doc(
			{"doctype": "Bin", "item_code": size, "warehouse": self.warehouse, "actual_qty": 5}
		).insert(ignore_permissions=True)
		variant = self.make_style_attribute_variant({"S": size}, template)
		frappe.db.set_value("Style Attribute Variant", variant.name, "is_published", 1)
		return variant.name

	def get_body(self, user: str, path: str) -> str:
		frappe.set_user(user)
		set_request(method="GET", path=path)
		return get_response().get_data(as_text=True)

	def read(self, user: str, read):
		frappe.set_user(user)
		return read()


class TestHiddenPricesOnTheSdk(PricesCase):
	def test_the_cards_of_a_grid_carry_no_price_for_a_visitor(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		visitor = self.read(VISITOR, catalog.list_products)
		self.assertEqual(len(visitor["products"]), 2)
		self.assertFalse(shows_a_price(visitor))
		for card in visitor["products"]:
			self.assertIsNone(card["price"])
			self.assertIsNone(card["compare_at_price"])
			self.assertTrue(card["prices_hidden"])
			# A product is still for sale to those who may see its price: only the amount is hidden.
			self.assertTrue(card["available"])
		for user in (CUSTOMER, STAFF):
			with self.subTest(user=user):
				listing = self.read(user, catalog.list_products)
				self.assertTrue(shows_a_price(listing))
				self.assertTrue(all("prices_hidden" not in card for card in listing["products"]))

	def test_a_pricing_rule_mark_is_a_price_said_otherwise_and_a_visitor_gets_none(self):
		mark = {"min_qty": 3}
		set_gate(custom_prices_shown=SIGNED_IN)
		with mock.patch.object(
			catalog.webshop_promotion, "get_marks", lambda names: dict.fromkeys(names, mark)
		):
			visitor = self.read(VISITOR, catalog.list_products)["products"]
			customer = self.read(CUSTOMER, catalog.list_products)["products"]
		self.assertTrue(visitor and not any("promotion" in card for card in visitor))
		self.assertTrue(customer and all(card["promotion"] == mark for card in customer))

	def test_the_shop_list_page_offers_a_visitor_no_price_sort_and_keeps_no_price_in_the_address(self):
		from commera.themes.commera_standard.pages.products import list as shop_list

		set_gate(custom_prices_shown=SIGNED_IN)
		for user, hidden in ((VISITOR, True), (CUSTOMER, False)):
			with self.subTest(user=user):
				self.as_user(user)
				sorts = [key for key, _label in shop_list.get_sort_options(False)]
				self.assertEqual(any(key in guest_gates.PRICE_SORTS for key in sorts), not hidden)
				selected = shop_list.get_selected_filters({"min": "1", "max": "60", "has_discount": "1"})
				self.assertEqual(
					(selected.min, selected.max, selected.has_discount),
					(None, None, False) if hidden else (1.0, 60.0, True),
				)

	def test_a_price_sort_or_filter_does_not_tell_a_visitor_the_prices(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		names = lambda page: [card["id"] for card in page["products"]]  # noqa: E731
		default = names(self.read(VISITOR, catalog.list_products))
		for sort in ("price_low", "price_high", "discount"):
			with self.subTest(sort=sort):
				self.assertEqual(names(self.read(VISITOR, lambda: catalog.list_products(sort=sort))), default)
		# A bound above every price still lists everything, and "on sale" is no filter.
		for bounds in ({"min_price": 1000000}, {"max_price": 1}, {"on_sale": True}):
			with self.subTest(bounds=bounds):
				self.assertEqual(
					sorted(names(self.read(VISITOR, lambda: catalog.list_products(**bounds)))),
					sorted(default),
				)
		# The same reads are real filters and sorts for a customer.
		self.assertEqual(
			len(self.read(CUSTOMER, lambda: catalog.list_products(min_price=1000000))["products"]), 0
		)
		self.assertNotEqual(
			names(self.read(CUSTOMER, lambda: catalog.list_products(sort="price_low"))),
			names(self.read(CUSTOMER, lambda: catalog.list_products(sort="price_high"))),
		)

	def test_the_price_range_of_the_facets_is_not_given_to_a_visitor(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		facet = self.read(VISITOR, catalog.list_products)["facets"]["price"]
		self.assertEqual((facet["min"], facet["max"]), (0, 0))
		facet = self.read(CUSTOMER, catalog.list_products)["facets"]["price"]
		self.assertEqual(facet["min"], CHEAP_PRICE)

	def test_a_product_page_read_has_no_price_for_a_visitor(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		product = self.read(VISITOR, lambda: catalog.get_product(self.route))
		self.assertFalse(shows_a_price(product))
		self.assertTrue(product["prices_hidden"])
		for variant in product["variants"]:
			self.assertIsNone(variant["price"])
			self.assertIsNone(variant["compare_at_price"])
			self.assertTrue(variant["available"])
		self.assertTrue(shows_a_price(self.read(CUSTOMER, lambda: catalog.get_product(self.route))))

	def test_a_price_read_by_item_code_is_empty_for_a_visitor(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		codes = self.size_item_codes
		self.assertFalse(shows_a_price(self.read(VISITOR, lambda: catalog.read_items(codes))))
		self.assertTrue(shows_a_price(self.read(CUSTOMER, lambda: catalog.read_items(codes))))

	def test_the_search_and_the_wishlist_give_a_visitor_no_price(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		query = self.variant.display_name
		for user, sees in ((VISITOR, False), (CUSTOMER, True)):
			with self.subTest(user=user):
				self.assertEqual(shows_a_price(self.read(user, lambda: catalog.search(query))), sees)
				self.assertEqual(shows_a_price(self.read(user, lambda: get_typeahead(query))), sees)
				self.assertEqual(
					shows_a_price(self.read(user, lambda: get_wishlist_prices([self.route]))), sees
				)

	def test_the_older_search_methods_give_a_visitor_no_price_either(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		query = self.variant.display_name
		for user, sees in ((VISITOR, False), (CUSTOMER, True)):
			with self.subTest(user=user):
				self.assertEqual(shows_a_price(self.read(user, lambda: legacy_typeahead(query))), sees)
				self.assertEqual(shows_a_price(self.read(user, lambda: get_search_results(query))), sees)

	def test_a_cached_answer_for_a_visitor_who_saw_prices_is_not_served_once_they_are_hidden(self):
		visitor = self.read(VISITOR, lambda: get_products(page_size=24))
		self.assertTrue(shows_a_price(visitor))
		set_gate(custom_prices_shown=SIGNED_IN)
		self.assertFalse(shows_a_price(self.read(VISITOR, lambda: get_products(page_size=24))))
		set_gate(custom_prices_shown=EVERYONE)
		self.assertTrue(shows_a_price(self.read(VISITOR, lambda: get_products(page_size=24))))


class TestHiddenPricesOnThePagesAndTheFiles(PricesCase):
	def test_no_page_and_no_file_gives_a_visitor_a_price(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		for path in (*PAGES, f"/products/{self.route}", f"/products/{self.route}.md"):
			with self.subTest(path=path):
				self.assertFalse(shows_a_price(self.get_body(VISITOR, path)))

	def test_a_date_of_the_sitemap_is_not_taken_for_a_price(self):
		"""The sitemap index tells when the catalogue last changed, to the microsecond: the digits of a price can be in it."""
		set_gate(custom_prices_shown=SIGNED_IN)
		for date in ("2099-12-31 10:25:04.321000", "2099-12-31 10:25:03.210555"):
			for name in (self.variant.name, self.second_page):
				frappe.db.set_value(PRODUCT, name, "modified", date, update_modified=False)
			with self.subTest(date=date):
				body = self.get_body(VISITOR, "/sitemap.xml")
				self.assertIn(date.replace(" ", "T"), body)
				self.assertFalse(shows_a_price(body))

	def test_the_same_pages_give_a_customer_and_the_staff_the_prices(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		for user in (CUSTOMER, STAFF):
			for path in (f"/products/{self.route}", "/products.md"):
				with self.subTest(user=user, path=path):
					self.assertTrue(shows_a_price(self.get_body(user, path)))

	def test_the_product_page_of_a_visitor_has_no_price_in_its_structured_data_nor_its_share_tags(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		body = self.get_body(VISITOR, f"/products/{self.route}")
		self.assertNotIn("og:price", body)
		self.assertNotIn("product:price", body)
		for block in re.findall(r'<script type="application/ld\+json">(.*?)</script>', body, re.S):
			self.assertNotIn('"offers"', block)
			self.assertNotIn('"price"', block)
		# The product itself is still described, to be found.
		self.assertIn(self.variant.display_name, body)

	def test_a_page_cached_for_a_visitor_who_saw_prices_is_not_served_once_they_are_hidden(self):
		path = f"/products/{self.route}"
		self.assertTrue(shows_a_price(self.get_body(VISITOR, path)))
		set_gate(custom_prices_shown=SIGNED_IN)
		self.assertFalse(shows_a_price(self.get_body(VISITOR, path)))

	def get_status(self, user: str, path: str) -> int:
		frappe.set_user(user)
		set_request(method="GET", path=path)
		return get_response().status_code

	def test_the_files_for_crawlers_have_no_price_for_a_visitor(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		for path in ("/llms-full.txt", "/llms.txt"):
			with self.subTest(path=path):
				self.assertFalse(shows_a_price(self.get_body(VISITOR, path)))
		# A member of staff who asks first does not leave his prices in the cache a visitor reads.
		self.assertTrue(shows_a_price(self.get_body(STAFF, "/llms-full.txt")))
		self.assertFalse(shows_a_price(self.get_body(VISITOR, "/llms-full.txt")))
		set_gate(custom_prices_shown=EVERYONE)
		self.assertTrue(shows_a_price(self.get_body(VISITOR, "/llms-full.txt")))

	def test_a_shop_that_hides_its_prices_has_no_priced_feed_for_anyone(self):
		"""The feed is public and cached once for everyone: it follows the public view, whoever asks."""
		self.assertEqual(self.get_status(VISITOR, FEED_PATH), 200)
		set_gate(custom_prices_shown=SIGNED_IN)
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.assertEqual(self.get_status(user, FEED_PATH), 404)

	def test_the_card_shared_on_a_network_carries_no_price(self):
		from commera.og.generator import build_variant_card_context

		variant = frappe.get_doc("Style Attribute Variant", self.variant.name)
		self.assertTrue(shows_a_price(build_variant_card_context(variant)))
		set_gate(custom_prices_shown=SIGNED_IN)
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertEqual(build_variant_card_context(variant)["price"], "")


class TestHiddenPricesInTheBuilder(PricesCase):
	def test_a_carousel_of_the_builder_carries_no_price_for_a_visitor_and_no_price_order(self):
		from commera import builder_blocks

		def cards_of(user, **arguments):
			frappe.set_user(user)
			cards = builder_blocks.commera_carousel_products(sort_order="asc", **arguments)
			return cards, [card["title"] for card in cards]

		set_gate(custom_prices_shown=SIGNED_IN)
		cards, by_price = cards_of(VISITOR, sort_by="standard_rate")
		self.assertEqual(len(cards), 2)
		self.assertFalse(shows_a_price(cards))
		self.assertTrue(all(card["prices_hidden"] for card in cards))
		# "Cheapest first" would give the prices away: the carousel keeps the order of the day it was made.
		self.assertEqual(by_price, cards_of(VISITOR)[1])
		customer_cards, customer_by_price = cards_of(CUSTOMER, sort_by="standard_rate")
		self.assertTrue(shows_a_price(customer_cards))
		self.assertNotEqual(customer_by_price, cards_of(CUSTOMER)[1])
		# "Discounted only" is a price filter too.
		self.assertEqual(len(cards_of(VISITOR, discounted_only=True)[0]), 2)
		self.assertEqual(len(cards_of(CUSTOMER, discounted_only=True)[0]), 1)


class TestTheGateReadsTheSameWhateverTheSurface(PricesCase):
	def test_with_the_choice_off_nothing_changes_for_a_visitor(self):
		listing = self.read(VISITOR, catalog.list_products)
		self.assertTrue(shows_a_price(listing))
		self.assertTrue(all("prices_hidden" not in card for card in listing["products"]))
		self.assertTrue(shows_a_price(self.get_body(VISITOR, f"/products/{self.route}")))
		self.assertFalse(guest_gates.hides_prices())
