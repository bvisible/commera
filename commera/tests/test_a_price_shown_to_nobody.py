# //// Neoffice — added file (no upstream equivalent)
"""A price shown to nobody is told by no call that buys, a signed-in customer's included; what the merchant opened himself, and
the cart of any other shop, stay. Each call goes the way Frappe takes: the guards, then its own handler (who may call, how)."""

import json

import frappe
from frappe.auth import CookieManager
from frappe.handler import execute_cmd
from frappe.utils import set_request

from commera.checkout.guest import CART_TOKEN_HEADER
from commera.localization.routing import StorefrontRedirect
from commera.sdk import cart as cart_sdk
from commera.tests.guest_gate_support import (
	CUSTOMER,
	EVERYONE,
	NOBODY,
	SIGNED_IN,
	VISITOR,
	GateCase,
	prints_a_price,
	set_gate,
)
from commera.tests.test_loyalty_points import PointsCase
from commera.tests.test_reseller_catalogues import ResellerCase

QUOTATION = "commera.api.storefront.browser_checkout.generate_quotation_for_cart"
CART = "commera.api.storefront.cart."
ADOPT = f"{CART}adopt_cart"
POINTS = "commera.api.storefront.neo_loyalty_points.set_cart_points"
REQUEST = "commera.api.storefront.wholesale.request_quote"
RESELLER = "commera.api.storefront.reseller_catalogues."
REFUSED = frappe.PermissionError


class AskedAsABrowser:
	"""What a call answers, as the browser reads it."""

	def setUp(self):
		super().setUp()
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.request_ip = "127.0.0.1"
		frappe.cache.delete_keys("rl:")

	def ask(self, user: str, method: str, http: str = "POST", token: str | None = None, **values) -> str:
		"""`token`: the cart of a visitor, as the browser that filled it sends it."""
		frappe.set_user(user)
		headers = {CART_TOKEN_HEADER: token} if token else {}
		set_request(method=http, path=f"/api/method/{method}", headers=headers)
		frappe.local.form_dict = frappe._dict(values, cmd=method)
		frappe.local.cookie_manager = CookieManager()
		for guard in frappe.get_hooks("auth_hooks"):
			if guard.startswith("commera."):
				frappe.get_attr(guard)()
		return frappe.as_json(execute_cmd(method))


class TestAPriceShownToNobody(AskedAsABrowser, GateCase):
	def setUp(self):
		super().setUp()
		self.token = frappe.generate_hash(length=32)
		self.item = self.size_item_codes[0]
		self.line = {"item_code": self.item, "qty": 1}
		# The calls that put a price on what the buyer holds, and what each one is sent.
		self.pricing = {
			QUOTATION: {"cart": {"items": [{"variant": {"item_code": self.item}, "qty": 1}]}},
			ADOPT: {"token": self.token},
			POINTS: {"points": 0},
		}
		# A visitor and a customer each filled a cart while the prices were shown.
		self.ask(VISITOR, f"{CART}add_lines", token=self.token, lines=[self.line])
		self.ask(CUSTOMER, f"{CART}add_lines", lines=[self.line])

	def test_no_call_tells_it_to_a_customer(self):
		for quotes in (0, 1):
			set_gate(custom_prices_shown=NOBODY, custom_quote_mode=quotes)
			for method, values in self.pricing.items():
				with self.subTest(method=method, quotes=quotes):
					self.assertRaises(REFUSED, self.ask, CUSTOMER, method, **values)

	def test_a_visitor_gets_none_and_a_customer_of_a_shop_that_shows_them_once_signed_in_does(self):
		for shown in (NOBODY, SIGNED_IN):
			set_gate(custom_prices_shown=shown)
			for method, values in self.pricing.items():
				with self.subTest(method=method, shown=shown):
					self.assertRaises(REFUSED, self.ask, VISITOR, method, **values)
		for method, values in self.pricing.items():
			with self.subTest(method=method):
				self.assertTrue(prints_a_price(self.ask(CUSTOMER, method, **values)))

	def test_the_cart_of_a_request_fills_follows_its_buyer_and_is_sent(self):
		"""A shop on quotes that shows its prices: nothing is bought there, and the cart is what is asked for."""
		set_gate(custom_prices_shown=EVERYONE, custom_quote_mode=1)
		self.assertRaises(REFUSED, self.ask, CUSTOMER, QUOTATION, **self.pricing[QUOTATION])
		self.assertRaises(REFUSED, self.ask, CUSTOMER, POINTS, points=0)
		self.ask(CUSTOMER, f"{CART}add_lines", lines=[self.line])
		held = json.loads(self.ask(CUSTOMER, ADOPT, token=self.token))["lines"]
		self.assertEqual([(line["item_code"], line["qty"]) for line in held], [(self.item, 3)])
		sent = json.loads(self.ask(CUSTOMER, REQUEST))
		self.assertEqual([(line["item_code"], line["qty"]) for line in sent["items"]], [(self.item, 3)])
		frappe.set_user(CUSTOMER)
		self.assertFalse((cart_sdk.get_priced_cart() or {}).get("lines"))

	def test_one_product_is_still_asked_for_and_its_price_is_not_told(self):
		set_gate(custom_prices_shown=NOBODY)
		sent = self.ask(CUSTOMER, REQUEST, lines=json.dumps([self.line]))
		self.assertEqual(json.loads(sent)["items"][0]["item_code"], self.item)
		self.assertFalse(prints_a_price(sent))

	def test_a_way_to_the_checkout_that_is_refused_ends_on_the_cart_page(self):
		"""The browser opens these three itself: a refusal of Frappe's would be a bare page of its own."""
		opened = (
			(CUSTOMER, "adopt_checkout_cart", "POST"),
			(CUSTOMER, "open_checkout", "GET"),
			(VISITOR, "claim_checkout_cart", "POST"),
		)
		for values in ({"custom_prices_shown": NOBODY}, {"custom_quote_mode": 1}, {"custom_maintenance": 1}):
			set_gate(
				**{"custom_prices_shown": EVERYONE, "custom_quote_mode": 0, "custom_maintenance": 0, **values}
			)
			for user, name, http in opened:
				with self.subTest(values=values, name=name):
					with self.assertRaises(StorefrontRedirect) as sent:
						self.ask(user, f"{CART}{name}", http, code="none")
					answer = sent.exception.get_response()
					self.assertEqual((answer.status_code, answer.headers["Location"]), (303, "/cart"))


class TestWhatTheMerchantOpenedHimselfStays(AskedAsABrowser, ResellerCase):
	def test_a_reseller_reads_the_prices_of_their_catalogue_in_a_shop_that_shows_none(self):
		self.addCleanup(set_gate, custom_prices_shown=EVERYONE)
		self.set_up_brand_and_margins(100)
		read = {}
		for shown in (EVERYONE, NOBODY):
			set_gate(custom_prices_shown=shown)
			self.assertRaises(
				REFUSED, self.ask, self.stranger, f"{RESELLER}search_catalogue_products", "GET", text=""
			)
			read[shown] = [
				self.ask(self.buyer, f"{RESELLER}{name}", http, **values)
				for name, http, values in (
					(
						"price_catalogue_examples",
						"POST",
						{"percent": 0, "rounding": "none", "with_vat": 0, "rules": "[]"},
					),
					("read_catalogue_choice", "POST", {"chosen": json.dumps(self.chosen)}),
					(
						"preview_catalogue",
						"POST",
						{"title": "T", "chosen": json.dumps(self.chosen), "options": "{}"},
					),
				)
			]
		self.assertEqual(read[NOBODY], read[EVERYONE])
		examples, choice, _drawn = read[NOBODY]
		self.assertIn("999.00", examples)
		self.assertIn("999.00", choice)


class TestAnOrdinaryShopKeepsItsCartAndItsPoints(AskedAsABrowser, PointsCase):
	def test_a_customer_takes_points_off_their_cart_and_reads_it(self):
		set_gate(
			custom_prices_shown=EVERYONE, custom_login_required=0, custom_quote_mode=0, custom_maintenance=0
		)
		shopper = self.shopper()
		self.shopping_cart(shopper).insert(ignore_permissions=True)
		before = json.loads(self.ask(shopper, f"{CART}get_cart", "GET"))
		after = json.loads(self.ask(shopper, POINTS, points=200))
		self.assertEqual(after["loyalty"]["used"], 200)
		self.assertAlmostEqual(after["total"], before["total"] - 10, 2)
