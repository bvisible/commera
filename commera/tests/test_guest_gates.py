# //// Neoffice — added file (no upstream equivalent)
"""What a merchant sets in the webshop's settings for a visitor — hidden prices, a shop for signed-in customers only,
quote mode, maintenance — proved on the pages and the API, as a visitor, a portal customer and a member of staff."""

import ast
import re
import sys
import types
from importlib.util import find_spec
from pathlib import Path
from unittest import skipUnless
from unittest.mock import patch

import frappe
from frappe.utils import set_request
from frappe.website.serve import get_response
from frappe.website.utils import clear_cache
from werkzeug.exceptions import HTTPException

from commera import guest_gates, neo_storefront_access
from commera.builder_themes.pages import is_builder_installed
from commera.commera_b2b import terms
from commera.discovery.merchant_feed import FEED_PATH
from commera.localization.routing import localize_request
from commera.neo_storefront_access import guard_api_request
from commera.platform.store_config import get_store_company
from commera.storefront import access as storefront_access
from commera.tests.guest_gate_support import (
	CUSTOMER,
	EVERYONE,
	NOBODY,
	SIGNED_IN,
	STAFF,
	VISITOR,
	GateCase,
	find_customer_methods,
	get_page_of_the_shop,
	offer_quotes_to_visitors,
	prints_a_price,
	set_gate,
)
from commera.tests.stand_ins import stand_in
from commera.tests.test_localization import use_storefront_languages

PACKAGE = Path(__file__).resolve().parents[1]
LISTING = "commera.api.storefront.products.get_products"
CART = "commera.api.storefront.cart.get_cart"
CHECKOUT = "commera.api.storefront.checkout.get"  # //// Neoffice
SIGN_IN = "commera.api.storefront.auth.log_in"
PAID = "commera.api.storefront.browser_checkout.confirm_payment"
# Every page that lists or sells the catalogue, and every text file a crawler reads.
CATALOGUE_PAGES = ("/", "/products", "/index.md", "/products.md", "/llms.txt", "/llms-full.txt")


def call_api(user: str, method: str):
	"""The guard of the API, as frappe runs it for a call of `method`."""
	frappe.set_user(user)
	with patch.dict(frappe.local.form_dict, {"cmd": method}, clear=False):
		guard_api_request()


class TestTheChoicesAreReadWhereTheMerchantMadeThem(GateCase):
	def test_on_a_site_that_never_migrated_nothing_is_hidden(self):
		set_gate(custom_prices_shown=SIGNED_IN, custom_login_required=1)
		with patch.object(guest_gates, "_fields", return_value={}):
			self.assertIsNone(guest_gates.get_closure())
			self.assertFalse(guest_gates.hides_prices())
			self.assertFalse(guest_gates.is_quote_mode())

	def test_a_visitor_sees_no_prices_when_the_merchant_hides_them_and_a_customer_still_does(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		for user, hidden in ((VISITOR, True), (CUSTOMER, False), (STAFF, False)):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertEqual(guest_gates.hides_prices(), hidden)
				# The public view (a feed, a shared picture) is the same for whoever asks.
				self.assertTrue(guest_gates.hides_public_prices())

	def test_the_site_profile_of_the_webshop_can_hide_prices_for_its_domain(self):
		self.addCleanup(setattr, frappe.local, "website_profile_doc", None)
		frappe.local.website_profile_doc = frappe._dict(hide_price_for_guest=1)
		self.as_user(VISITOR)
		self.assertTrue(guest_gates.hides_prices())
		self.as_user(CUSTOMER)
		self.assertFalse(guest_gates.hides_prices())

	def test_the_shop_is_for_signed_in_customers_only_when_the_merchant_says_so(self):
		set_gate(custom_login_required=1)
		for user, closure in ((VISITOR, "login"), (CUSTOMER, None), (STAFF, None)):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertEqual(guest_gates.get_closure(), closure)

	def test_quote_mode_is_a_checkout_that_is_off(self):
		set_gate(custom_quote_mode=1)
		self.assertTrue(guest_gates.is_quote_mode())
		set_gate(custom_quote_mode=0)
		self.assertFalse(guest_gates.is_quote_mode())

	def test_a_shop_whose_purchase_was_off_shows_its_products_and_takes_no_request(self):
		self.addCleanup(frappe.db.set_default, guest_gates.PURCHASE_OFF, None)
		for off, mode, takes_nothing in ((1, "catalogue", True), (0, "online", False)):
			with self.subTest(off=off):
				frappe.db.set_default(guest_gates.PURCHASE_OFF, off)
				self.assertEqual(guest_gates.get_buying_mode(), mode)
				self.assertFalse(guest_gates.is_quote_mode())
				self.assertEqual(guest_gates.takes_no_order(), takes_nothing)

	def test_a_shop_closed_for_now_is_closed_to_all_but_its_team(self):
		set_gate(custom_maintenance=1)
		for user, closure in (
			(VISITOR, "closed"),
			(CUSTOMER, "closed"),
			(STAFF, None),
			("Administrator", None),
		):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertEqual(guest_gates.get_closure(), closure)

	def test_the_cache_key_of_a_visitor_differs_from_the_key_of_a_customer_only_while_a_choice_applies(self):
		self.as_user(VISITOR)
		self.assertEqual(guest_gates.get_cache_suffix(), "")
		set_gate(custom_prices_shown=SIGNED_IN)
		self.assertEqual(guest_gates.get_cache_suffix(), "~p")
		self.as_user(CUSTOMER)
		self.assertEqual(guest_gates.get_cache_suffix(), "")


class PageCase(GateCase):
	def setUp(self):
		super().setUp()
		use_storefront_languages(self, "en", published=("en",))

	def get_status(self, user: str, path: str) -> int:
		return get_page_of_the_shop(user, path).status_code

	def forget_the_request(self) -> None:
		"""What localize_request leaves for the rest of a request, and the addresses the site keeps as missing."""
		if hasattr(frappe.local, "website_settings"):
			del frappe.local.website_settings
		frappe.local.flags.pop("home_page", None)
		frappe.local.lang = "en"
		frappe.local.request_cache.clear()
		frappe.cache.delete_value("website_404")

	def ask(self, address: str, user: str = VISITOR) -> int:
		return self.answer(address, user).status_code

	def answer(self, address: str, user: str = VISITOR):
		"""The answer to a real request on a site whose home is the shop's: the language leaves the address before frappe
		looks for its page, and a language of a website's own home is that website's."""
		self.forget_the_request()
		self.addCleanup(self.forget_the_request)
		frappe.set_user(user)
		set_request(method="GET", path=address)
		neo_storefront_access.install_site_search_guard()
		with (
			patch("frappe.website.path_resolver.get_home_page", return_value="index"),
			patch("commera.site_home.find", return_value=None),
		):
			try:
				localize_request()
			except HTTPException as answer:
				return answer.get_response()
			return get_response()


class TestAClosedShopLeaksNothingOfTheCatalogue(PageCase):
	def test_every_page_of_the_catalogue_is_closed_to_a_visitor_and_open_to_a_customer(self):
		set_gate(custom_login_required=1)
		for path in (
			*CATALOGUE_PAGES,
			f"/products/{self.route}",
			FEED_PATH,
			"/storefront-cart",
			"/cart/X-1",
		):
			with self.subTest(path=path):
				self.assertEqual(self.get_status(VISITOR, path), 403)
		for user in (CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.assertNotEqual(self.get_status(user, "/products"), 403)

	def test_beside_a_closed_shop_the_websites_own_home_stays_open(self):
		if not is_builder_installed():
			self.skipTest("Frappe Builder is not installed on this site")
		set_gate(custom_login_required=1)
		page = frappe.new_doc("Builder Page")
		page.update({"page_title": "ZZ site home", "route": "zz-site-home", "blocks": "[]", "published": 1})
		page.insert(ignore_permissions=True)
		for home, status in ((page.route, 200), ("index", 403)):
			with self.subTest(home=home):
				self.assertEqual(get_page_of_the_shop(VISITOR, "/", home=home).status_code, status)

	def test_the_sitemap_of_a_closed_shop_lists_no_product(self):
		"""A website beside the shop keeps a sitemap of its own pages: the shop's products are not in it."""
		set_gate(custom_login_required=1)
		for path, listed in (
			("/sitemap.xml", "sitemap-products-1.xml"),
			("/sitemap-products-1.xml", self.route),
		):
			with self.subTest(path=path):
				frappe.set_user(CUSTOMER)
				set_request(method="GET", path=path)
				open_body = get_response().get_data(as_text=True)
				frappe.set_user(VISITOR)
				set_request(method="GET", path=path)
				closed_body = get_response().get_data(as_text=True)
				self.assertIn(listed, open_body)
				self.assertNotIn(listed, closed_body)

	def test_a_closed_shop_still_lets_a_visitor_sign_in(self):
		set_gate(custom_login_required=1)
		for path in ("/account/login", "/account/signup", "/storefront-login"):
			with self.subTest(path=path):
				self.assertNotEqual(self.get_status(VISITOR, path), 403)

	def write_page(self, route: str) -> None:
		"""A page of the website, beside the shop: a contact, a privacy statement."""
		frappe.get_doc(
			{
				"doctype": "Web Page",
				"title": f"ZZ {route}",
				"route": route,
				"published": 1,
				"content_type": "Rich Text",
				"main_section": "<p>Words of the site.</p>",
			}
		).insert(ignore_permissions=True)
		self.addCleanup(clear_cache, route)

	def test_a_page_a_visitor_may_read_is_open_in_every_language(self):
		"""Who asks for an account reads the terms, the privacy statement and the form in his language."""
		use_storefront_languages(self, "en", published=("en", "de"))
		terms_of_sale = frappe.get_doc(
			{"doctype": "Terms and Conditions", "title": "ZZ Gate Terms", "terms": "<p>We deliver.</p>"}
		).insert(ignore_permissions=True)
		set_gate(custom_login_required=1, **{terms.SETTING: terms_of_sale.name})
		self.write_page("zz-privacy")
		for path in (terms.PAGE, f"{terms.PAGE}.html", "/zz-privacy", "/zz-privacy ", "/login"):
			for prefix in ("", "/de"):
				with self.subTest(address=prefix + path):
					self.assertEqual(self.ask(prefix + path), 200)
		for path in ("/account/login", "/account/signup", "/storefront-login"):
			with self.subTest(address=f"/de{path}"):
				self.assertEqual(self.ask(f"/de{path}"), self.ask(path))
				self.assertNotEqual(self.ask(f"/de{path}"), 403)

	def test_a_page_of_the_shop_stays_closed_in_every_language(self):
		use_storefront_languages(self, "en", published=("en", "de"), unpublished=("fr",))
		set_gate(custom_login_required=1)
		for path in (
			*CATALOGUE_PAGES,
			f"/products/{self.route}",
			FEED_PATH,
			"/cart",
			"/cart/X-1",
			"/storefront-cart",
			"/account/orders",
			"/account/addresses",
			"/b2b",
			"/page/about",
			"/track-order",
			"/ct/autumn/products",
			"/og-image/x.jpg",
		):
			for prefix in ("", "/de", "/fr", "/de/de"):
				with self.subTest(address=prefix + path):
					# "/de/" may go to "/de" first, which is closed.
					expected = (301, 403) if prefix and path == "/" else (403,)
					self.assertIn(self.ask(prefix + path), expected)
		self.assertEqual(self.ask("/de"), 403)

	def test_an_address_typed_another_way_is_judged_by_the_page_it_draws(self):
		"""The renderers drop a space, a backslash, a "./" or an .html: "/products%20" drew the list of a closed shop."""
		use_storefront_languages(self, "en", published=("en", "de"))
		addresses = (
			"/products ",
			"/products\\",
			"/products.html",
			"/products.html ",
			"/./products/list",
			"/products.md ",
			f"/products/{self.route} ",
			f"/products/{self.route}.html",
			f"/ products/{self.route}",
			"/llms-full.txt ",
			"/llms-full.txt.html",
			"/cart ",
			"/account/orders ",
			"/og_image_render",
			"/shop_web_page",
		)
		for values, status in (
			({"custom_login_required": 1}, 403),
			({"custom_login_required": 1, "custom_maintenance": 1}, 503),
		):
			set_gate(**values)
			for prefix in ("", "/de"):
				for path in addresses:
					# The account and the website stay open in a shop closed for now: there, one still signs in.
					expected = 403 if path in ("/account/orders ", "/shop_web_page") else status
					with self.subTest(address=prefix + path, status=status):
						self.assertEqual(self.ask(prefix + path), expected)
		set_gate(custom_login_required=0, custom_maintenance=0, storefront_published=0)
		for address in ("/products ", "/de/products ", "/llms-full.txt ", "/./products/list"):
			with self.subTest(address=address, published=False):
				self.assertEqual(self.ask(address), 503)

	def test_the_page_of_an_address_nobody_has_shows_no_product_of_a_closed_shop(self):
		"""It ends on the new arrivals of the shop: any wrong address told a visitor their names and their prices."""
		use_storefront_languages(self, "en", published=("en", "de"))

		def shown(address, user=VISITOR):
			answer = self.answer(address, user)
			self.assertEqual(answer.status_code, 404)
			return "/products/" in answer.get_data(as_text=True)

		self.assertTrue(shown("/zz-nobody-has-it"))
		set_gate(custom_login_required=1)
		self.assertFalse(shown("/zz-nobody-has-it"))
		self.assertFalse(shown("/de/zz-nobody-has-it"))
		self.assertTrue(shown("/zz-nobody-has-it", CUSTOMER))
		for closed in ({"custom_maintenance": 1}, {"custom_maintenance": 0, "storefront_published": 0}):
			with self.subTest(closed=closed):
				set_gate(custom_login_required=0, **closed)
				self.assertFalse(shown("/zz-nobody-has-it"))

	def test_an_address_that_climbs_the_folders_is_no_page(self):
		"""The router looks for the file it leads to, and a browser never sends one: 404, closed shop or not."""
		use_storefront_languages(self, "en", published=("en", "de"))
		addresses = (
			"/feeds/../products/list",
			"/feeds/../llms-full.txt",
			"/de/feeds/../../www/products/list",
			"/track-order/../products/list",
			"/cart/X-1:9,x/../../account/login",
			"/..",
		)
		for values in ({"custom_login_required": 1}, {"custom_maintenance": 1}, {}):
			set_gate(custom_login_required=0, custom_maintenance=0)
			set_gate(**values)
			for address in addresses:
				with self.subTest(address=address, **values):
					self.assertEqual(self.ask(address), 404)

	def test_capitals_lead_to_a_closed_page_never_to_the_catalogue(self):
		use_storefront_languages(self, "en", published=("en", "de"))
		set_gate(custom_login_required=1)
		for path in ("/PRODUCTS", f"/Products/{self.route}", "/CART", "/PRODUCTS ", "/Products.html"):
			for prefix in ("", "/de"):
				with self.subTest(address=prefix + path):
					self.assertIn(self.ask(prefix + path), (301, 403))

	def test_a_product_the_old_shop_still_draws_is_closed_with_the_shop(self):
		"""Where the old shop is installed beside this one, its pages keep addresses of their own."""
		self.enterContext(patch("commera.listed_addresses.is_webshop_installed", return_value=True))
		use_storefront_languages(self, "en", published=("en", "de"))
		frappe.get_doc(
			{"doctype": "Website Item", "name": "ZZ-OLD", "route": "zz-old/zz-cup", "published": 1}
		).db_insert()
		for values, status in (({"custom_login_required": 1}, 403), ({"custom_maintenance": 1}, 503)):
			set_gate(**values)
			for address in (
				"/zz-old/zz-cup",
				"/de/zz-old/zz-cup",
				"/zz-old/zz-cup.html",
				"/all-products/index",
				"/occasions/zz-none",
			):
				with self.subTest(address=address, status=status):
					self.assertEqual(self.ask(address), status)

	def test_a_page_the_site_wrote_at_an_address_of_the_old_shop_stays_open(self):
		self.write_page("occasions/zz-wedding")
		set_gate(custom_login_required=1)
		for installed in (True, False):
			with (
				self.subTest(old_shop=installed),
				patch("commera.listed_addresses.is_webshop_installed", return_value=installed),
			):
				self.assertEqual(self.ask("/occasions/zz-wedding"), 200)

	def test_the_old_shop_goes_on_while_this_one_is_not_open_yet(self):
		frappe.get_doc(
			{"doctype": "Website Item", "name": "ZZ-OLD", "route": "zz-old/zz-cup", "published": 1}
		).db_insert()
		self.enterContext(patch("commera.listed_addresses.is_webshop_installed", return_value=True))
		set_gate(storefront_published=0)
		frappe.set_user(VISITOR)
		set_request(method="GET", path="/zz-old/zz-cup")
		self.assertFalse(storefront_access.PrivateStorefrontPage("zz-old/zz-cup").can_render())

	def test_a_theme_page_written_for_one_language_is_a_page_of_the_shop(self):
		use_storefront_languages(self, "en", published=("en", "de"))
		pages = {"/de/lookbook", "/lookbook"}
		for language, open_to_a_visitor in (("de", False), (None, True)):
			with (
				self.subTest(language=language),
				patch(
					"commera.shop_themes.theme_resolver.find_theme_page",
					side_effect=lambda path, code=None, page=("lookbook", language): (
						(path, code) == page or None
					),
				),
			):
				self.assertEqual(neo_storefront_access.is_website_page(pages), open_to_a_visitor)

	def test_a_shop_not_open_yet_or_closed_for_now_keeps_its_products_closed_in_every_language(self):
		"""Only the shop for signed-in customers has visitors who ask for an account."""
		use_storefront_languages(self, "en", published=("en", "de"))
		self.write_page("zz-privacy")
		set_gate(custom_login_required=1, custom_maintenance=1)
		self.assertEqual(self.ask("/de/products"), 503)
		self.assertEqual(self.ask("/de/zz-privacy"), 200)
		set_gate(custom_maintenance=0, storefront_published=0)
		self.assertEqual(self.ask("/de/zz-privacy"), 503)

	def test_the_cart_is_closed_however_its_address_is_typed(self):
		use_storefront_languages(self, "en", published=("en", "de"))
		closed = {"custom_quote_mode": 1, "custom_quote_requests": "Nobody"}
		for values, status in ((closed, 404), ({"custom_prices_shown": NOBODY}, 403)):
			set_gate(custom_quote_mode=0, custom_prices_shown=EVERYONE)
			set_gate(**values)
			for address in ("/cart", "/cart ", "/cart.html", "/./cart/cart", "/de/cart "):
				with self.subTest(address=address, status=status):
					self.assertEqual(self.ask(address), status)

	def test_the_closed_page_leaves_no_trace_in_the_search_index_and_asks_for_a_sign_in(self):
		set_gate(custom_login_required=1)
		frappe.set_user(VISITOR)
		set_request(method="GET", path="/products")
		response = get_response()
		self.assertEqual(response.headers["X-Robots-Tag"], "noindex")
		self.assertEqual(response.headers["Cache-Control"], "no-store")
		self.assertIn("/login?redirect-to=", response.get_data(as_text=True))
		self.assertNotIn(self.route, response.get_data(as_text=True))

	def test_a_shop_closed_for_now_answers_503_with_the_message_to_all_but_the_staff(self):
		set_gate(
			custom_maintenance=1,
			custom_maintenance_message="Back at nine, we are counting stock.",
		)
		for user in (VISITOR, CUSTOMER):
			with self.subTest(user=user):
				frappe.set_user(user)
				set_request(method="GET", path="/products")
				response = get_response()
				self.assertEqual(response.status_code, 503)
				self.assertIn("counting stock", response.get_data(as_text=True))
				self.assertTrue(int(response.headers["Retry-After"]) > 0)
		self.assertNotEqual(self.get_status("Administrator", "/products"), 503)


class TestThePagesThatSellAreClosedWhereTheShopDoesNotSellHere(PageCase):
	"""A cart, a checkout and a cart link price what a visitor holds: they are closed to a visitor who may not see
	prices, and to everyone in a shop that takes quote requests."""

	def get_page(self, user: str, path: str):
		frappe.set_user(user)
		set_request(method="GET", path=path)
		return get_response()

	def selling_paths(self):
		return (
			"/cart",
			"/cart/checkout",
			f"/cart/{self.size_item_codes[0]}:1",
			"/storefront-cart",
			"/en/cart",
		)

	def test_a_visitor_who_may_not_see_prices_cannot_open_a_cart_and_a_customer_can(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		for path in self.selling_paths():
			with self.subTest(path=path):
				response = self.get_page(VISITOR, path)
				self.assertEqual(response.status_code, 403)
				self.assertFalse(prints_a_price(response.get_data(as_text=True)))
				self.assertIn("/login?redirect-to=", response.get_data(as_text=True))
		for user in (CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.assertNotIn(self.get_page(user, "/cart").status_code, (403, 404))

	def test_a_shop_on_quotes_whose_requests_are_closed_has_no_cart_and_says_where_to_ask(self):
		frappe.db.set_value("Commera Settings", "Commera Settings", "contact_email", "quotes@example.com")
		self.forget_settings()
		set_gate(custom_quote_mode=1, custom_quote_requests="Nobody")
		for user in (VISITOR, CUSTOMER, STAFF):
			for path in self.selling_paths():
				with self.subTest(user=user, path=path):
					response = self.get_page(user, path)
					self.assertEqual(response.status_code, 404)
					self.assertIn("quotes@example.com", response.get_data(as_text=True))

	def test_in_a_shop_on_quotes_the_cart_is_the_request_and_nothing_is_paid(self):
		offer_quotes_to_visitors(self)
		set_gate(custom_quote_mode=1)
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				response = self.get_page(user, "/cart")
				body = response.get_data(as_text=True)
				self.assertEqual(response.status_code, 200)
				self.assertIn("My request", body)
				self.assertNotIn("Order summary", body)
				self.assertNotIn("Continue to checkout", body)
				self.assertEqual(self.get_page(user, "/cart/checkout").status_code, 404)


class TestTheProductPageSwapsItsButtons(PageCase):
	"""A page that cannot sell does not show a button that sells."""

	ADD_TO_CART = "add_to_cart()"

	def get_body(self, user: str, path: str | None = None) -> str:
		frappe.set_user(user)
		set_request(method="GET", path=path or f"/products/{self.route}")
		return get_response().get_data(as_text=True)

	def test_a_visitor_who_may_not_see_prices_is_led_to_sign_in_not_to_a_cart(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		body = self.get_body(VISITOR)
		self.assertIn("Sign in to see the price", body)
		self.assertNotIn(self.ADD_TO_CART, body)
		self.assertFalse(prints_a_price(body))
		for user in (CUSTOMER, STAFF):
			with self.subTest(user=user):
				body = self.get_body(user)
				self.assertIn(self.ADD_TO_CART, body)
				self.assertNotIn("Sign in to see the price", body)

	def test_a_shop_that_shows_no_price_to_anyone_is_asked_for_it_and_never_says_to_sign_in(self):
		frappe.db.set_value("Commera Settings", "Commera Settings", "contact_email", "prices@example.com")
		self.forget_settings()
		set_gate(custom_prices_shown=NOBODY, custom_quote_requests="Nobody")
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				body = self.get_body(user)
				self.assertIn("Ask for a price", body)
				self.assertIn("mailto:prices@example.com", body)
				self.assertNotIn("Sign in to see the price", body)
				self.assertNotIn(self.ADD_TO_CART, body)
				self.assertFalse(prints_a_price(body))

	def test_a_shop_that_shows_no_price_to_anyone_takes_the_request_of_one_product_and_prints_no_price(self):
		offer_quotes_to_visitors(self)
		set_gate(custom_prices_shown=NOBODY)
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				body = self.get_body(user)
				self.assertIn("Ask for a quote", body)
				self.assertIn("We reply within one working day.", body)
				self.assertNotIn(self.ADD_TO_CART, body)
				self.assertFalse(prints_a_price(body))

	def test_a_shop_on_quotes_puts_its_products_in_a_request_for_everyone(self):
		offer_quotes_to_visitors(self)
		set_gate(custom_quote_mode=1)
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				body = self.get_body(user)
				self.assertIn("Add to my request", body)
				self.assertIn("The price depends on the quantity.", body)
				self.assertNotIn("Add to cart", body)
				self.assertNotIn("Continue to checkout", body)  # the cart's window

	def test_a_shop_on_quotes_whose_requests_are_closed_gives_its_address_to_everyone(self):
		frappe.db.set_value("Commera Settings", "Commera Settings", "contact_email", "quotes@example.com")
		self.forget_settings()
		set_gate(custom_quote_mode=1, custom_quote_requests="Nobody")
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				body = self.get_body(user)
				self.assertIn("Request a quote", body)
				self.assertIn("quotes@example.com", body)
				self.assertNotIn(self.ADD_TO_CART, body)
				self.assertNotIn("$dispatch('open-cart')", body)
				self.assertNotIn("$store.cart.open", body)
				self.assertNotIn("Continue to checkout", body)  # the cart's window

	def test_the_bar_of_the_builder_leads_to_the_closed_pages_and_carries_no_catalogue(self):
		from commera import shop_chrome

		set_gate(custom_login_required=1)
		frappe.set_user(VISITOR)
		bridge = shop_chrome.get_bridge()
		self.assertIsNotNone(bridge)
		blob = " ".join(str(value) for value in bridge.values())
		self.assertFalse(prints_a_price(blob))
		self.assertNotIn(self.variant.display_name, blob)
		# The search leads to the website's own search, which leaves a closed shop out of its results.
		self.assertEqual(self.get_status(VISITOR, bridge["cart_url"]), 403)

	def test_the_bar_of_the_builder_has_no_cart_where_the_shop_takes_no_order(self):
		from commera import shop_chrome

		frappe.set_user(VISITOR)
		with patch.object(shop_chrome, "get_sdk_html", return_value=""):
			self.assertNotIn("header-icon--cart", str(shop_chrome.get_bridge()["head_html"]))
			set_gate(custom_quote_mode=1, custom_quote_requests="Nobody")
			self.assertIn("header-icon--cart", str(shop_chrome.get_bridge()["head_html"]))
			# The shop's own pages say it in their header section: the bridge adds nothing there.
			self.assertEqual(shop_chrome.get_bridge(shop_page=True)["head_html"], "")


class TestTheClosedCartSaysWhatWouldHelp(PageCase):
	"""The page that answers instead of the cart: signing in is offered only where it shows the prices."""

	EMAIL, PHONE = "prices@example.com", "+41 24 000 00 00"

	def show_prices_to(self, who: str, email: str | None = None, phone: str | None = None):
		frappe.db.set_value(
			"Commera Settings", "Commera Settings", {"contact_email": email, "contact_phone": phone}
		)
		# The company's own details would answer in their place (test_shop_contact.py).
		company = get_store_company()
		frappe.db.set_value("Company", company, {"email": None, "phone_no": None})
		frappe.clear_document_cache("Company", company)
		self.addCleanup(frappe.clear_document_cache, "Company", company)
		self.forget_settings()
		set_gate(custom_prices_shown=who)

	def read_cart(self, user: str, path: str = "/cart") -> str:
		frappe.set_user(user)
		set_request(method="GET", path=path)
		response = get_response()
		self.assertEqual(response.status_code, 403)
		return response.get_data(as_text=True)

	def test_prices_shown_to_nobody_send_everyone_to_the_shop_and_no_one_to_the_sign_in(self):
		self.show_prices_to(NOBODY, self.EMAIL, self.PHONE)
		for user in (VISITOR, CUSTOMER, STAFF):
			for path in ("/cart", "/cart/checkout"):
				with self.subTest(user=user, path=path):
					body = self.read_cart(user, path)
					self.assertIn("This shop does not show its prices online.", body)
					self.assertIn("Contact us for a price or an order.", body)
					self.assertIn(f'href="mailto:{self.EMAIL}"', body)
					self.assertIn(f'href="tel:{self.PHONE}"', body)
					self.assertNotIn("Sign in", body)
					self.assertNotIn("/login", body)

	def test_a_shop_without_contact_details_leads_to_its_contact_page(self):
		# A new site has its contact page switched off.
		frappe.db.set_single_value("Contact Us Settings", "is_disabled", 0)
		self.show_prices_to(NOBODY)
		body = self.read_cart(VISITOR)
		self.assertIn("This shop does not show its prices online.", body)
		self.assertIn("Contact us for a price or an order.", body)
		# That link, and the way back to the products.
		self.assertEqual((body.count("<a "), body.count('href="/products"')), (2, 1))
		self.assertIn('contact">Write to the shop</a>', body)

	def test_one_contact_detail_makes_one_link(self):
		self.show_prices_to(NOBODY, phone=self.PHONE)
		body = self.read_cart(CUSTOMER)
		self.assertIn("Contact us for a price or an order.", body)
		# That link, and the way back to the products.
		self.assertEqual((body.count("<a "), body.count('href="/products"')), (2, 1))

	def test_prices_shown_to_customers_still_send_a_visitor_to_the_sign_in(self):
		self.show_prices_to(SIGNED_IN, self.EMAIL)
		body = self.read_cart(VISITOR)
		self.assertIn("Sign in to see the prices and order.", body)
		self.assertIn('href="/login?redirect-to=', body)
		self.assertIn('href="/products"', body)
		self.assertNotIn("does not show its prices", body)
		self.assertNotIn(self.EMAIL, body)


class TestTheWebsiteSearchDoesNotListAClosedShop(PageCase):
	"""frappe's /search lists published categories by route, next to the website's own pages."""

	def search(self, user: str):
		from commera import neo_storefront_access
		from commera.storefront import access as storefront_access

		rows = [
			frappe._dict(doctype="Item Group", name="Shirts", route="products/shirts", title="Shirts"),
			frappe._dict(doctype="Web Page", name="About", route="about", title="About us"),
		]
		frappe.set_user(user)
		return [
			row.route
			for row in neo_storefront_access.guard_site_search(lambda *args, **kwargs: rows)("shirt")
		]

	def test_a_visitor_of_a_closed_shop_gets_the_website_pages_only(self):
		self.assertEqual(self.search(VISITOR), ["products/shirts", "about"])
		set_gate(custom_login_required=1)
		self.assertEqual(self.search(VISITOR), ["about"])
		for user in (CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.assertEqual(self.search(user), ["products/shirts", "about"])

	def test_a_frappe_without_a_website_search_still_answers(self):
		"""Frappe 16 has no frappe.www.search, and the guard is set before every request."""
		with stand_in({"frappe.www.search": None}):
			with patch.object(neo_storefront_access, "install_old_shop_guards") as old_shop:
				neo_storefront_access.install_site_search_guard()
		old_shop.assert_called_once_with()

	@skipUnless(find_spec("frappe.www.search"), "this Frappe has no website search")
	def test_the_search_the_website_page_and_the_method_read_is_guarded(self):
		import frappe.www.search as site_search

		neo_storefront_access.install_site_search_guard()
		neo_storefront_access.install_site_search_guard()
		self.assertTrue(site_search.web_search.closes_the_shop)
		self.assertFalse(getattr(site_search.web_search.__wrapped__, "closes_the_shop", False))


class TestTheApiRefusesWhatThePagesRefuse(GateCase):
	def test_a_closed_shop_answers_a_visitor_with_its_open_methods_only(self):
		set_gate(custom_login_required=1)
		with self.assertRaises(frappe.PermissionError):
			call_api(VISITOR, LISTING)
		with self.assertRaises(frappe.PermissionError):
			call_api(VISITOR, CART)
		call_api(VISITOR, SIGN_IN)
		call_api(CUSTOMER, LISTING)
		call_api(STAFF, LISTING)

	def test_a_method_meets_its_door_under_every_name_frappe_runs_it_by(self):
		set_gate(custom_login_required=1)
		other = types.ModuleType("commera.zz_other_module")
		other.get_products = frappe.get_attr(LISTING)
		addresses = (
			f"/api/method/{LISTING}",
			f"/api/method/{LISTING}/zz",
			f"/api/v1/method/{LISTING}/zz/",
			f"/api/v2/method/{LISTING}",
			"/api/method/commera.zz_other_module.get_products",
			"/api/v2/method/Zz Doctype/get_products",
		)
		frappe.set_user(VISITOR)
		with (
			stand_in({"commera.zz_other_module": other}),
			patch("frappe.modules.utils.load_doctype_module", return_value=other),
			patch.dict(frappe.local.form_dict, {"cmd": None}),
		):
			for address in addresses:
				with self.subTest(address=address):
					set_request(method="GET", path=address)
					self.assertRaises(frappe.PermissionError, guard_api_request)
			for address in ("/api/method/ping", "/api/method/zz.not.there", "/api/v2/method/login"):
				with self.subTest(address=address):
					set_request(method="GET", path=address)
					guard_api_request()

	def test_an_unpublished_shop_answers_a_visitor_with_its_open_methods_only(self):
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		self.forget_settings()
		with self.assertRaises(frappe.PermissionError):
			call_api(VISITOR, LISTING)
		call_api(VISITOR, SIGN_IN)
		call_api(VISITOR, PAID)
		call_api(STAFF, LISTING)

	def test_upstreams_guard_leaves_a_shop_closed_for_now_to_ours(self):
		"""It would refuse a quote, or an order, opened by the link of its e-mail."""
		by_link = "commera.api.storefront.quotes.get_quote"
		for closure, refused in ((None, False), ("login", False), ("unpublished", True)):
			with (
				self.subTest(closure=closure),
				patch.object(storefront_access, "get_api_method", return_value=by_link),
				patch.object(neo_storefront_access, "get_standing_closure", return_value=closure),
			):
				if refused:
					self.assertRaises(frappe.PermissionError, storefront_access.block_private_storefront_api)
				else:
					storefront_access.block_private_storefront_api()

	def test_a_shop_closed_for_now_answers_503_but_keeps_signing_in_and_the_providers_calls_open(self):
		"""The page a payment comes back to: test_a_closed_shop.py."""
		set_gate(custom_maintenance=1)
		for user in (VISITOR, CUSTOMER):
			with self.subTest(user=user), self.assertRaises(frappe.SessionStopped):
				call_api(user, LISTING)
		call_api(VISITOR, SIGN_IN)
		call_api(VISITOR, "commera.commera_payment_gateways.api.handle_webhook")

	def test_hidden_prices_keep_the_catalogue_but_refuse_a_visitor_a_cart(self):
		set_gate(custom_prices_shown=SIGNED_IN)
		call_api(VISITOR, LISTING)
		with self.assertRaises(frappe.PermissionError):
			call_api(VISITOR, CART)
		call_api(CUSTOMER, CART)

	# //// Neoffice — the cart of a shop that sells on quotes is a request (b2b/quote_requests.py): it closes with them.
	def test_quote_mode_keeps_the_catalogue_and_the_cart_that_asks_and_refuses_to_sell(self):
		set_gate(custom_quote_mode=1)
		for asks in (True, False):
			with patch("commera.b2b.quote_requests.may_request", return_value=asks):
				for user in (VISITOR, CUSTOMER):
					with self.subTest(user=user, asks=asks):
						call_api(user, LISTING)
						if asks:
							call_api(user, CART)
						else:
							self.assertRaises(frappe.PermissionError, call_api, user, CART)
						self.assertRaises(frappe.PermissionError, call_api, user, CHECKOUT)

	def test_a_method_that_is_not_ours_is_left_to_frappe(self):
		set_gate(custom_login_required=1)
		call_api(VISITOR, "frappe.auth.get_logged_user")


class TestTheOldShopDoesNotAnswerWhatTheShopRefuses(PageCase):
	"""The old shop's pages and methods answer beside ours: they follow the same settings."""

	PRICED = "webshop.webshop.shopping_cart.product_info.get_product_info_for_website"
	CART_WRITE = "webshop.webshop.shopping_cart.cart.update_cart"

	def test_a_page_typed_with_capitals_goes_to_the_address_the_shop_serves(self):
		for typed, goes_to in (
			("/PRODUCTS", "/products"),
			("/Products/some-shirt", "/products/some-shirt"),
			("/CART/X-1", "/cart/X-1"),
			("/Products.md", "/products.md"),
		):
			with self.subTest(typed=typed):
				frappe.set_user(VISITOR)
				set_request(method="GET", path=typed)
				response = get_response()
				self.assertEqual(response.status_code, 301)
				self.assertEqual(response.headers["Location"], goes_to)
		set_request(method="GET", path="/PRODUCTS", query_string="sort_by=price_low&min=1")
		self.assertEqual(get_response().headers["Location"], "/products?sort_by=price_low&min=1")
		for untouched in ("/products", "/Products-of-ours", "/account/Login"):
			set_request(method="GET", path=untouched)
			self.assertIsNone(neo_storefront_access.get_lowercase_address(), untouched)
		set_request(method="POST", path="/PRODUCTS")
		self.assertIsNone(neo_storefront_access.get_lowercase_address())

	def test_the_methods_of_the_old_shop_that_read_a_price_or_fill_a_cart_follow_the_settings(self):
		for method in (self.PRICED, self.CART_WRITE):
			self.assertEqual(guest_gates.get_method_class(method), guest_gates.BUYING)
		cases = (
			({"custom_login_required": 1}, frappe.PermissionError),
			({"custom_prices_shown": SIGNED_IN}, frappe.PermissionError),
			({"custom_quote_mode": 1}, frappe.PermissionError),
			({"custom_maintenance": 1}, frappe.SessionStopped),
		)
		for values, refused in cases:
			for method in (self.PRICED, self.CART_WRITE):
				with self.subTest(values=values, method=method):
					set_gate(**values)
					with self.assertRaises(refused):
						call_api(VISITOR, method)
					signed_in = "custom_prices_shown" in values or "custom_login_required" in values
					# Its cart is read by nobody any more: test_the_former_shop_is_silent_once_this_one_is_open.py.
					if signed_in and method == self.PRICED:
						call_api(CUSTOMER, method)
					set_gate(**{field: EVERYONE if field == "custom_prices_shown" else 0 for field in values})
		call_api(VISITOR, self.PRICED)

	def test_the_old_shops_llms_txt_steps_aside_where_the_shop_is_closed(self):
		import types

		class Renderer:
			def can_render(self):
				return True

		module = types.ModuleType("webshop.webshop.seo.llms")
		module.LlmsTxtRenderer = Renderer
		self.enterContext(patch.dict(frappe.local.conf, {"commera_active": 1}))
		with stand_in({"webshop.webshop.seo.llms": module}):
			neo_storefront_access.install_old_shop_guards()
			neo_storefront_access.install_old_shop_guards()
			self.assertTrue(Renderer.can_render.closes_the_shop)
			self.assertFalse(getattr(Renderer.can_render.__wrapped__, "closes_the_shop", False))
			self.assertTrue(Renderer().can_render())
			set_gate(custom_login_required=1)
			frappe.set_user(VISITOR)
			self.assertFalse(Renderer().can_render())
			frappe.set_user(CUSTOMER)
			self.assertTrue(Renderer().can_render())

	def test_the_old_shops_maintenance_page_answers_no_more_once_commera_runs(self):
		import types

		class Renderer:
			mode = "Webshop Only"

			def get_maintenance_mode(self):
				return self.mode

			def can_render(self):
				return True

		name = "webshop.webshop.page_renderers.maintenance_renderer"
		module = types.ModuleType(name)
		module.MaintenancePageRenderer = Renderer
		with stand_in({name: module}):
			neo_storefront_access.install_old_shop_guards()
			with patch.dict(frappe.local.conf, {"commera_active": 1}):
				self.assertFalse(Renderer().can_render())
				# the veil over the whole website is not the shop's
				Renderer.mode = "Website and Webshop"
				self.assertTrue(Renderer().can_render())
				Renderer.mode = "Webshop Only"
			with patch.dict(frappe.local.conf, {"commera_active": 0}):
				self.assertTrue(Renderer().can_render())


class TestEveryGuestMethodIsClassified(GateCase):
	def test_no_guest_method_of_commera_is_missing_from_the_table_or_stale_in_it(self):
		"""A guest method that is in no class is a hole nobody decided: the build fails until it is placed."""
		found = set()
		for path in PACKAGE.rglob("*.py"):
			parts = path.relative_to(PACKAGE).parts
			if "tests" in parts or path.name.startswith("test_"):
				continue
			tree = ast.parse(path.read_text())
			module = ".".join((*parts[:-1], path.stem))
			for node in ast.walk(tree):
				if isinstance(node, ast.FunctionDef):
					for decorator in node.decorator_list:
						source = ast.unparse(decorator)
						if "allow_guest=True" in source or "rate_limited_guest_api" in source:
							found.add(f"commera.{module}.{node.name}")
		self.assertEqual(sorted(found - set(guest_gates.METHOD_CLASS)), [])
		# The buying calls of signed-in people are in it too: test_a_closed_shop.TestEveryCallOfACustomerHasItsPlace.
		self.assertEqual(sorted(set(guest_gates.METHOD_CLASS) - found - find_customer_methods()), [])
