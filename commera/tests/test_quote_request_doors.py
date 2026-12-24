# //// Neoffice — added file (no upstream equivalent)
"""The doors of a quote request: what of the shop stays open where the cart is a request, the page that asks, the link
of the e-mail, and the anti-robot between a visitor and the merchant."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request

from commera import guest_forms, guest_gates, shop, shop_chrome
from commera.api.storefront import quotes as quotes_api
from commera.b2b import quote_request_page, quote_requests
from commera.neo_storefront_access import ClosedBuyingPage
from commera.patches import open_the_pages_of_a_quote
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import DEFAULT_ROUTES
from commera.tests.test_quote_requests import QuoteRequestCase

CODES = r"^cart/(?!checkout$|recover$|quote$)(?P<codes>.+)$"


class DoorCase(QuoteRequestCase):
	def sell(self, mode, *, prices_hidden=False, nobody_sees=False):
		for module, name, value in (
			(shop, "get_buying_mode", mode),
			(guest_gates, "hides_prices", prices_hidden),
			(guest_gates, "hides_public_prices", prices_hidden),
			(guest_gates, "shows_no_price", nobody_sees),
		):
			mock = patch.object(module, name, return_value=value)
			mock.start()
			self.addCleanup(mock.stop)

	def is_closed(self, path):
		with self.set_user("Guest"):
			set_request(method="GET", path=path)
			return ClosedBuyingPage(path.strip("/")).can_render()

	def assertDoors(self, **closed):
		pages = {
			"cart": "/cart",
			"request": "/cart/quote",
			"link": "/cart/X-1:2",
			"checkout": "/cart/checkout",
			"recovery": "/cart/recover",
		}
		self.assertEqual({name: self.is_closed(pages[name]) for name in closed}, closed)


class TestTheDoorsOfTheRequestCart(DoorCase):
	def test_the_cart_that_is_a_request_opens_and_nothing_is_paid_there(self):
		self.sell(shop.QUOTE)
		self.assertDoors(cart=False, request=False, link=False, checkout=True, recovery=True)
		for path in ("/cart/checkout/", "/cart/./checkout", "/cart//checkout", "/cart/checkout.html"):
			with self.subTest(path=path):
				self.assertTrue(self.is_closed(path))
		self.assertFalse(guest_gates.is_cart_closed())
		self.assertFalse(shop_chrome.get_bridge()["cart_closed"])

	def test_without_quotes_everything_that_sells_closes(self):
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		self.sell(shop.QUOTE)
		self.assertDoors(cart=True, request=True, link=True, checkout=True)
		self.assertTrue(guest_gates.is_cart_closed())
		self.assertTrue(shop_chrome.get_bridge()["cart_closed"])

	def test_prices_shown_to_nobody_leave_the_request_of_one_product(self):
		self.sell(shop.ONLINE, prices_hidden=True, nobody_sees=True)
		self.assertDoors(cart=True, request=False, link=True, checkout=True)
		self.assertTrue(guest_gates.is_cart_closed())

	def test_prices_shown_once_signed_in_ask_to_sign_in_first(self):
		self.sell(shop.ONLINE, prices_hidden=True)
		self.assertDoors(cart=True, request=True)

	def test_a_catalogue_opens_none_of_them(self):
		self.sell(shop.CATALOGUE)
		self.assertDoors(cart=True, request=True, checkout=True)

	def test_an_online_shop_closes_nothing(self):
		self.sell(shop.ONLINE)
		self.assertDoors(cart=False, request=False, link=False, checkout=False)
		self.assertFalse(guest_gates.is_cart_closed())


class TestThePageThatAsks(DoorCase):
	def open(self, user="Guest", **form):
		with self.browser(user):
			return quote_request_page.describe(form)

	def test_it_asks_for_the_cart(self):
		page = self.open()
		self.assertEqual((page["lines"], page["source"], page["is_cart"]), (None, "Cart", False))
		self.assertEqual((page["form"], page["person"], page["asks_po_no"]), (guest_forms.QUOTE, None, False))
		self.assertIn("+", page["phone_countries"][0]["isd"])

	def test_it_asks_for_the_product_that_leads_to_it(self):
		page = self.open(item=self.item, qty="12")
		(line,) = page["lines"]
		self.assertEqual((line["qty"], line["rate"], line["amount"]), (12, 24, 288))
		self.assertTrue(line["product"]["title"])
		self.assertEqual(page["source"], "Product")
		self.assertEqual(self.open(item=self.item, sold_out="1")["source"], "Sold Out Product")
		self.assertEqual(self.open(item=self.item, qty="0")["lines"][0]["qty"], 1)
		self.assertEqual(self.open(item=self.item, qty="9999")["lines"][0]["qty"], 100)

	def test_a_price_on_request_or_hidden_is_not_told(self):
		self.sell(shop.ONLINE, prices_hidden=True, nobody_sees=True)
		(line,) = self.open(item=self.item)["lines"]
		self.assertEqual((line["rate"], line["amount"], line["on_request"]), (None, None, True))
		self.assertNotIn("24.0", frappe.as_json(line["product"]))

	def test_nothing_to_ask_for_opens_no_page(self):
		self.assertIsNone(self.open(item=self.create_item(sale_rate=10.0)), "not on sale in the shop")
		self.assertIsNone(self.open(item="zz-none"))
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		self.assertIsNone(self.open())

	def test_a_signed_in_customer_finds_their_name_and_no_guard(self):
		account = self.create_shopper()
		page = self.open(account)
		self.assertEqual((page["form"], page["person"]["email"]), (None, account))


class TestTheAddresses(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)

	def test_the_page_that_asks_is_not_read_as_a_cart_link(self):
		import re

		patterns = [
			route["url_pattern"] for route in DEFAULT_ROUTES if re.match(route["url_pattern"], "cart/quote")
		]
		self.assertEqual(patterns, ["^cart/quote$"])

	def test_a_shop_already_installed_gets_them(self):
		routes = {"parent": "Shop Theme Settings", "parenttype": "Shop Theme Settings"}
		frappe.db.delete("Shop Themed Route", routes | {"url_pattern": "^cart/quote$"})
		frappe.db.set_value(
			"Shop Themed Route", routes | {"url_pattern": CODES}, "url_pattern", CODES.replace("|quote$", "")
		)
		frappe.db.set_value(
			"Shop Themed Route", routes | {"url_pattern": "^account/quotes/detail$"}, "requires_auth", 1
		)

		open_the_pages_of_a_quote.execute()

		rows = {
			row.url_pattern: row.requires_auth
			for row in frappe.get_all(
				"Shop Themed Route", filters=routes, fields=["url_pattern", "requires_auth"]
			)
		}
		self.assertEqual(rows.get("^cart/quote$"), 0)
		self.assertEqual(rows.get("^account/quotes/detail$"), 0)
		self.assertIn(CODES, rows)
		self.assertNotIn(CODES.replace("|quote$", ""), rows)


class TestTheGuardOfAVisitorsRequest(QuoteRequestCase):  # role-check: ok self.browser() is the buyer
	def post(self, user="Guest", **values):
		sent = {
			"contact": {"full_name": "Lou Berger", "company": "Auberge Exemple", "email": self.email},
			"lines": [{"item_code": self.item, "qty": 12}],
			"token": "T1",
			"elapsed": "5200",
			"captcha": "c",
			**values,
		}
		with self.browser(user):
			return quotes_api.request_quote(**sent)

	def test_a_person_reaches_the_merchant_and_the_guard_saw_the_whole_request(self):
		answer = self.post(note="Can you engrave it?")

		self.assertTrue(answer["display_id"])
		(form,), seen = self.guard.call_args
		self.assertEqual(form, guest_forms.QUOTE)
		self.assertEqual((seen["token"], seen["elapsed"], seen["captcha"]), ("T1", "5200", "c"))
		self.assertEqual((seen["address"], seen["text"]), (self.email, "Can you engrave it?"))
		self.assertIn(self.item, seen["about"])
		self.held.assert_not_called()

	def test_the_same_request_twice_is_kept_once(self):
		self.guard.return_value = frappe._dict(repeated=True, reasons=[])
		before = frappe.db.count("Quotation")

		answer = self.post()

		self.assertEqual((answer["email"], answer["display_id"]), (self.email, None))
		self.assertEqual(frappe.db.count("Quotation"), before)
		self.assertFalse(frappe.db.exists("Lead", {"email_id": self.email}))

	def test_a_doubtful_one_waits_with_its_lines_and_writes_to_nobody(self):
		self.guard.return_value = frappe._dict(repeated=False, reasons=["token missing"])
		before = frappe.db.count("Quotation")

		answer = self.post(note="Can you engrave it?", needed_by="2099-01-15")

		self.assertEqual((answer["email"], answer["display_id"]), (self.email, None))
		(reasons,), kept = self.held.call_args
		self.assertEqual((reasons, kept["address"]), (["token missing"], self.email))
		for part in ("12 \u00d7", "Can you engrave it?", "Auberge Exemple"):
			self.assertIn(part, kept["text"])
		self.assertEqual(frappe.db.count("Quotation"), before)
		self.assertFalse(frappe.db.exists("Lead", {"email_id": self.email}))
		self.assertEqual((self.mails, self.told), ([], []))

	def test_what_the_visitor_must_correct_does_not_use_up_their_try(self):
		for wrong in (
			{"lines": [{"item_code": "zz-none", "qty": 1}]},
			{"lines": None},
			{"needed_by": "2001-01-01"},
			{"contact": {"full_name": "", "email": self.email}},
		):
			with self.subTest(wrong=wrong), self.assertRaises(frappe.ValidationError):
				self.post(**wrong)
		self.guard.assert_not_called()

	def test_a_signed_in_customer_is_known_already(self):
		self.assertTrue(self.post(self.create_shopper())["display_id"])
		self.guard.assert_not_called()

	def test_where_nothing_guards_the_form_a_visitor_is_not_offered_it(self):
		with patch.object(guest_forms, "theme_installed", return_value=False):
			with self.browser():
				self.assertFalse(quote_requests.may_request())
			with self.browser(self.create_shopper()):
				self.assertTrue(quote_requests.may_request())
