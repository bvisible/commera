# //// Neoffice — added file (no upstream equivalent)

# What the default theme shows for a product on request and for a size on backorder.

import re
from unittest.mock import patch
from urllib.parse import quote

import frappe
from erpnext.stock.utils import get_or_make_bin

from commera import guest_gates, sdk, shop
from commera.catalog.grid import get_product_list
from commera.discovery import seo
from commera.sdk import catalog
from commera.shop_themes.render import render_themed_template
from commera.tests.shop_sheet_support import use_sheets
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import shop_sheet, used_units
from commera.webshop_catalog.storefront import mark_on_request


def render_section(product, blocks=(), **settings):
	shown = {"thumbnail_position": "bottom", "show_quantity": 1, "show_rating": 1, "show_wishlist": 1}
	shown["show_brand"] = 1
	section = frappe._dict(
		id="main_product",
		blocks=list(blocks),
		editor_attributes="",
		settings=frappe._dict({**shown, **settings}),
	)
	context = {
		"product": product,
		"section": section,
		"theme": frappe._dict(card_image_fit="Fit", show_vendor=0),
		"breadcrumb_links": [],
		"in_wishlist": False,
		"commera": sdk,
	}
	return render_themed_template("theme://sections/main_product.html", context)


def render_price(product):
	template = '{% from "components/macros/price.html" import price %}{{ price(product) }}'
	return render_themed_template(template, {"product": product, "commera": sdk})


class StorefrontPageCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		frappe.db.set_value("Commera Settings", None, "contact_email", "shop@example.test")
		frappe.db.set_value("Commera Settings", None, "contact_phone", "+41 21 000 00 00")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.first, self.second = self.size_item_codes

	def get_product(self):
		return catalog.get_product(self.variant.route)


class TestPriceOnRequestPage(StorefrontPageCase):
	def setUp(self):
		super().setUp()
		# A shop that takes requests for a quote shows that button instead, with one link to the shop (quote.html).
		frappe.db.set_single_value("Commera Settings", "custom_quote_requests", "Nobody")
		shop_sheet.write_item(self.first, {"price_on_request": 1})
		shop_sheet.write_item(self.second, {"price_on_request": 1})

	def test_the_page_says_price_on_request_and_offers_the_contact_details(self):
		html = render_section(self.get_product())

		self.assertIn(">Price on request</p>", html)
		self.assertIn("mailto:shop@example.test", html)
		self.assertIn("tel:+41 21 000 00 00", html)
		self.assertNotIn("add_to_cart()", html)  # neither the buttons nor the sticky bar of a phone
		self.assertNotIn("calculated at checkout", html)  # there is nothing to check out

	def test_a_page_on_request_can_still_be_saved_for_later(self):
		html = render_section(self.get_product())

		self.assertIn('@click="toggle_wishlist()"', html)

	def test_the_card_price_line_says_it(self):
		cards = get_product_list(product_list=[self.variant.name])

		card = catalog.get_product_cards(cards)[0]
		html = render_price(card)

		self.assertIn("Price on request", html)
		self.assertNotIn("Unavailable", html)


class TestOneSizeOnRequest(StorefrontPageCase):
	"""One size has a price, the other is on request: its page sells the first and leads to the price of the second."""

	def setUp(self):
		super().setUp()
		self.set_price(self.first, 10)
		get_or_make_bin(self.first, self.warehouse)
		frappe.db.set_value("Bin", {"item_code": self.first, "warehouse": self.warehouse}, "actual_qty", 5)
		shop_sheet.write_item(self.second, {"price_on_request": 1})

	def render(self, chosen, **contact):
		product = {**self.get_product(), "selected_variant_id": chosen}
		product["contact"] = {**(product.get("contact") or {}), **contact}
		return render_section(product)

	def take_no_quote(self):
		frappe.db.set_single_value("Commera Settings", "custom_quote_requests", "Nobody")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_the_size_can_be_chosen(self):
		html = self.render(self.first)

		chips = re.findall(r'<button type="button" @click="set_variant\(variants\[\d\]\)"([^>]*)', html)
		self.assertEqual(len(chips), 2)
		self.assertFalse([chip for chip in chips if " disabled" in chip])
		self.assertEqual(html.count('aria-description="Price on request"'), 1)

	def test_the_price_and_the_cart_stay_for_the_size_that_is_sold(self):
		html = self.render(self.first)

		self.assertRegex(html, r'x-show="asks_price" style="display: none"')
		self.assertRegex(html, r'x-ref="add_button" x-show="!asks_price" @click="add_to_cart\(\)"')
		self.assertIn("asks_price ? $el.dataset.asked : money(price)", html)

	def test_the_chosen_size_asks_for_its_price_in_place_of_the_cart(self):
		html = self.render(self.second)

		self.assertIn(">Price on request</p>", html)
		# The page and the bar of a phone, as they are before the script runs.
		self.assertEqual(len(re.findall(r'<div x-show="asks_price" class="flex', html)), 2)
		self.assertEqual(html.count(f"/cart/quote?item={quote(self.second)}"), 2)
		self.assertEqual(
			len(re.findall(r'x-show="!asks_price" style="display: none" @click="add_to_cart', html)), 2
		)
		self.assertNotIn("For a quantity or a precise date.", html)

	def test_a_shop_without_quotes_gives_its_own_details(self):
		self.take_no_quote()
		reached = {"email": None, "page": None, "phone": None}
		for contact, link in (
			({"email": "shop@example.test"}, "mailto:shop@example.test?subject="),
			({"page": "/contact"}, "/contact"),
			({"phone": "+41 21 000 00 00"}, "tel:+41 21 000 00 00"),
		):
			with self.subTest(contact):
				html = self.render(self.second, **{**reached, **contact})
				self.assertRegex(html, rf'<a href="{re.escape(link)}[^>]*>Ask for a price</a>')
				self.assertNotIn("/cart/quote?item=", html)

		self.assertIn("Contact us for a price or an order.", self.render(self.second, **reached))

	def test_a_shop_that_sells_nothing_asks_nothing_beside_a_price(self):
		with patch.object(guest_gates, "get_buying_mode", return_value=shop.CATALOGUE):
			product = self.get_product()
		self.assertTrue(product["catalogue_only"])

		html = render_section({**product, "selected_variant_id": self.first})

		self.assertNotIn("Ask for a price", html)
		self.assertNotIn("data-buy-bar", html)

	def test_a_used_unit_already_sold_is_not_asked_for(self):
		product = {**self.get_product(), "selected_variant_id": self.second}
		for variant in product["variants"]:
			if variant["id"] == self.second:
				variant["condition"] = "Used"
		with patch.object(used_units, "get_sold_items", return_value={self.second}):
			html = render_section(product)

		self.assertNotIn('aria-description="Price on request"', html)
		self.assertEqual(html.count('<div x-show="asks_price" style="display: none" class="flex'), 2)

	def test_the_price_of_the_sold_size_says_nothing_of_a_request(self):
		shop_sheet.write_item(self.second, {"price_on_request": 0})
		self.set_price(self.second, 12)

		html = render_section(self.get_product())

		self.assertNotRegex(html, r"asks_price\b")


class TestThePriceIsOnRequest(StorefrontPageCase):
	"""What the search and the cart say of it."""

	def test_the_search_says_it_in_place_of_the_price(self):
		html = render_themed_template("theme://components/search_results.html", {"commera": sdk})

		self.assertEqual(html.count("""x-show="!product.price_on_request" x-html='money(product, """), 2)
		self.assertEqual(html.count('x-show="product.price_on_request">Price on request</span>'), 2)
		self.assertEqual(html.count("x-html='money(product, "), 2)

	def test_a_line_whose_price_was_taken_off_is_on_request_and_not_gone(self):
		lines = [
			{"item_code": self.first, "available": False},
			{"item_code": self.second, "available": False},
			{"item_code": "sold", "available": True},
		]
		shop_sheet.write_item(self.first, {"price_on_request": 1})
		for is_request, mark in ((False, "price_on_request"), (True, "on_request")):
			with self.subTest(mark), patch.object(guest_gates, "has_request_cart", return_value=is_request):
				marked = [dict(line) for line in lines]
				mark_on_request(marked)
				self.assertEqual([line.get(mark, False) for line in marked], [True, False, False])
				other = "on_request" if mark == "price_on_request" else "price_on_request"
				self.assertFalse([line for line in marked if line.get(other)])

	def test_the_cart_and_the_checkout_say_it(self):
		macros = "components/neo/availability.html"
		template = f'{{% from "{macros}" import refused_label, checkout_blocked_notice %}}{{{{ refused_label() }}}}{{{{ checkout_blocked_notice() }}}}'
		html = render_themed_template(template, {"commera": sdk})

		self.assertRegex(html, r'<span x-show="!line.price_on_request">Not available in ')
		self.assertRegex(html, r'<span x-cloak x-show="line.price_on_request">Price on request</span>')
		self.assertRegex(
			html, r'x-show="is_blocked_by_a_price\(\$store.cart\)"[^>]*>Remove the items whose price'
		)
		self.assertRegex(
			html, r'x-show="is_blocked_by_a_market\(\$store.cart\)"[^>]*>Remove the items not available'
		)

		lines = "components/macros/summary_line.html"
		for page in (
			'{% include "components/cart_contents.html" %}',
			f'{{% from "{lines}" import summary_line %}}{{{{ summary_line("", "", "", "", "", unavailable="!line.available") }}}}',
		):
			with self.subTest(page):
				html = render_themed_template(page, {"commera": sdk})
				self.assertIn('x-show="line.price_on_request">Price on request</span>', html)


class TestBackorderPage(StorefrontPageCase):
	def setUp(self):
		super().setUp()
		self.set_price(self.first, 10)
		self.set_price(self.second, 10)
		shop_sheet.write_item(self.first, {"on_backorder": 1})

	def test_the_size_on_backorder_is_flagged_in_the_page_data(self):
		html = render_section(self.get_product())

		self.assertIn('"backorder": true', html)
		self.assertIn("On backorder", html)

	def test_search_engines_are_told_a_size_is_on_backorder(self):
		size = {"available": True, "backorder": True}
		in_stock = {"available": True}

		self.assertEqual(seo.with_schema_availability(size)["availability"], "https://schema.org/BackOrder")
		self.assertEqual(seo.with_schema_availability(in_stock)["availability"], "https://schema.org/InStock")
