# //// Neoffice — added file (no upstream equivalent)
"""The pages of a quote as their reader gets them: the one where it is asked for, and the quote itself, opened by the link
of its e-mail, by its owner, or by somebody else."""

import json
import re
from html import unescape
from unittest.mock import patch

import frappe
from frappe.utils import add_days, nowdate
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import guest_forms, guest_gates, shop
from commera.b2b import quote_requests, quotes
from commera.shop_themes.doctype.shop_theme.shop_theme import get_theme_context, render_theme_context
from commera.shop_themes.theme_resolver import ThemePageRenderer
from commera.tests.test_quote_requests import QuoteRequestCase

REQUEST_PAGE = ("cart/quote", "pages/cart/quote.html")
QUOTE_PAGE = ("account/quotes/detail", "pages/account/quotes/detail.html")
CART_PAGE = ("cart", "pages/cart/cart.html")


class PageCase(QuoteRequestCase):
	def read(self, page, user="Guest", **form):
		"""The page as `user` opens it, and with their cookies."""
		path, template = page
		theme = get_theme_context("Commera Standard")
		with self.browser(user):
			request = Request(EnvironBuilder(path=f"/{path}", query_string=form).get_environ())
			with (
				patch.object(frappe.local, "request", request),
				patch.object(frappe.local, "form_dict", frappe._dict(form)),
				render_theme_context(theme),
			):
				renderer = ThemePageRenderer(path)
				renderer.theme_dirs = theme["dirs"]
				renderer.template_path = template
				return unescape(renderer.render().get_data(as_text=True))

	def read_data(self, html, component):
		"""What the page hands to its script."""
		written = html[html.index(f"{component}(") + len(component) + 1 :]
		return json.JSONDecoder().raw_decode(written)[0]


class TestThePageWhereAQuoteIsAsked(PageCase):
	def test_a_visitor_gives_their_name_and_address_behind_the_guard(self):
		html = self.read(REQUEST_PAGE)

		self.assertIn("No commitment.", html)
		self.assertIn("We reply within one working day.", html)
		for field in ("full_name", "company", "email", "phone", "needed_by", "note"):
			with self.subTest(field=field):
				self.assertIn(f'name="{field}"', html)
		self.assertNotIn('name="po_no"', html)
		data = self.read_data(html, "quote_request")
		self.assertEqual((data["form"], data["person"], data["lines"]), (guest_forms.QUOTE, None, None))

	def test_a_customer_finds_their_address_and_does_not_change_it(self):
		account = self.create_shopper()
		html = self.read(REQUEST_PAGE, account)

		data = self.read_data(html, "quote_request")
		self.assertEqual((data["form"], data["person"]["email"]), (None, account))
		self.assertRegex(html, r'name="email"[^>]* readonly')

	def test_one_product_is_asked_for_with_its_quantity(self):
		data = self.read_data(self.read(REQUEST_PAGE, item=self.item, qty="12"), "quote_request")
		self.assertEqual([(line["item_code"], line["qty"]) for line in data["lines"]], [(self.item, 12)])

	def test_a_shop_that_closed_its_requests_leads_back_to_the_cart(self):
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		self.assertRaises(frappe.Redirect, self.read_context)
		self.assertIn("/cart", frappe.local.flags.redirect_location)

	def read_context(self):
		from commera.themes.commera_standard.pages.cart import quote

		with self.browser():
			quote.get_context(frappe._dict())


class TestTheCartThatLeadsToAQuote(PageCase):
	def test_the_second_button_follows_who_may_ask(self):
		self.assertIn('/cart/quote"', self.read(CART_PAGE))
		self.assertIn("Continue to checkout", self.read(CART_PAGE))
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		self.assertNotIn('/cart/quote"', self.read(CART_PAGE))

	def test_a_shop_on_quotes_has_a_request_and_no_total(self):
		with patch.object(shop, "get_buying_mode", return_value=shop.QUOTE):
			guest_gates.reset()
			html = self.read(CART_PAGE)
		self.assertIn("My request", html)
		self.assertIn("Nothing to pay now.", html)
		self.assertNotIn("Order summary", html)
		self.assertNotIn("Continue to checkout", html)


class TestTheQuoteOnItsPage(PageCase):  # role-check: ok self.browser() is the buyer
	def quote(self, **values):
		quotation = self.ask(**values)
		self.key = self.send(quotation, 21, merchant_note="Engraving included.")
		return quotation

	def test_the_link_opens_it_with_everything_to_decide(self):
		quotation = self.quote()
		html = self.read(QUOTE_PAGE, id=quotation.name, key=self.key)

		for text in ("Valid until", "Engraving included.", "Accept and pay", "Decline quote", "12 \u00d7 "):
			with self.subTest(text=text):
				self.assertIn(text, html)
		self.assertRegex(html, r"download_quote\?quote_name=[^\"]+&key=" + re.escape(self.key))
		data = self.read_data(html, "quote_page")
		self.assertEqual((data["key"], data["needs_acceptance"], data["grand_total"]), (self.key, True, 252))
		self.assertEqual(data["address_title"], "Auberge Exemple")

	def test_it_stands_without_an_account_and_offers_one(self):
		quotation = self.quote()
		html = self.read(QUOTE_PAGE, id=quotation.name, key=self.key)
		self.assertNotIn("data-account-main", html)
		self.assertIn(f"Create an account with {self.email}.", html)

	def test_without_its_key_a_visitor_reads_nothing_and_is_led_to_sign_in(self):
		quotation = self.quote()
		for form in ({}, {"key": "wrong"}, {"key": self.key[:-1]}):
			with self.subTest(form=form):
				html = self.read(QUOTE_PAGE, id=quotation.name, **form)
				self.assertIn("Open it by the link of your email, or sign in.", html)
				self.assertIn("/account/login?redirect-to=", html)
				for secret in (self.email, "Auberge Exemple", "Engraving included.", "Accept and pay"):
					self.assertNotIn(secret, html)

	def test_another_customer_reads_nothing_of_it(self):
		quotation = self.quote()
		html = self.read(QUOTE_PAGE, self.create_shopper(), id=quotation.name)
		self.assertIn("You don't have access to this quote.", html)
		self.assertNotIn("Engraving included.", html)

	def test_its_owner_reads_it_in_their_account(self):
		account = self.create_shopper()
		with self.browser(account):
			name = quote_requests.submit_request({}, lines=[{"item_code": self.item, "qty": 2}])["name"]
		quotation = frappe.get_doc("Quotation", name)
		self.send(quotation, 21)
		html = self.read(QUOTE_PAGE, account, id=name)
		self.assertIn("data-account-main", html)
		self.assertIn("Accept and pay", html)
		self.assertNotIn("Create an account with", html)

	def test_a_request_waits_for_its_price_and_names_no_total(self):
		quotation = self.ask()
		frappe.db.set_value("Quotation Item", quotation.items[0].name, {"rate": 0, "amount": 0})
		key = quotes.quote_access.set_access_key(quotation)
		html = self.read(QUOTE_PAGE, id=quotation.name, key=key)
		self.assertIn("We prepare your quote", html)
		self.assertIn("Withdraw request", html)
		self.assertIn("On request", html)
		self.assertNotIn("Estimated total", html)
		self.assertNotIn("Accept and pay", html)
		self.assertNotIn("download_quote", html)

	def test_each_end_of_a_quote_says_what_it_is_and_offers_no_payment(self):
		cases = {
			"This quote has expired": {"valid_till": add_days(nowdate(), -1)},
			# Closed by its buyer, by the merchant or at the desk: nobody is told they did it.
			"This quote is closed": {"commera_b2b_quote_status": "Declined"},
			"Nothing will be ordered or charged.": {"status": "Lost"},
		}
		for text, values in cases.items():
			with self.subTest(text=text):
				quotation = self.quote()
				frappe.db.set_value("Quotation", quotation.name, values)
				html = self.read(QUOTE_PAGE, id=quotation.name, key=self.key)
				self.assertIn(text, html)
				self.assertNotIn("Accept and pay", html)
				self.assertNotIn(">Declined<", html)

	def test_what_no_parcel_carries_is_billed_to_one_address_and_delivered_to_none(self):
		quotation = self.quote()
		spoken = (
			">Delivery</dt>",
			"Delivery address",
			"Delivery and billing address",
			"The invoice goes to the same",
		)
		for handed, delivered in (({}, True), ({self.item: ""}, False)):
			with (
				self.subTest(delivered=delivered),
				patch("commera.shipping.not_shipped.get_items_not_shipped", return_value=handed),
			):
				html = self.read(QUOTE_PAGE, id=quotation.name, key=self.key)
				self.assertEqual([words in html for words in spoken], [delivered] * len(spoken))
				self.assertIn("Billing address", html)

	def test_a_quote_replaced_leads_to_the_new_one(self):
		quotation = self.quote()
		first_key = self.key
		self.merchant()
		revised = frappe.get_doc("Quotation", quotes.revise_admin_quote(quotation.name)["name"])
		self.assertIn("The seller is preparing", self.read(QUOTE_PAGE, id=quotation.name, key=first_key))
		self.send(revised, 20)
		html = self.read(QUOTE_PAGE, id=quotation.name, key=first_key)
		self.assertIn("View latest quote", html)
		self.assertIn(revised.name, html)
