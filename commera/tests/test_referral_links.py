# //// Neoffice — added file (no upstream equivalent). The old shop's links that carry a code (referral_links.py).
"""`?sp=` credits a sales partner on the order; `?coupon=`, `?cc=` and `?discount=` put a code on the cart."""

from contextlib import contextmanager, suppress
from unittest.mock import patch
from urllib.parse import quote

import frappe
from frappe.auth import CookieManager
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import referral_links
from commera.api import server_cart
from commera.commera_b2b.offline import TRANSFER
from commera.referral_links import (
	CODE_COOKIE,
	CODE_FIELD_COUNTER,
	LINK_MAX_AGE,
	PARTNER_COOKIE,
	apply_link_code,
	remember_link_codes,
)
from commera.sdk import cart as cart_sdk
from commera.shop_themes.theme_resolver import load_page_controller
from commera.tests.test_market_cart import MarketCartTestCase
from commera.tests.test_offline_payments import OfflineCase


@contextmanager
def visiting(query: str = "", cookies: dict | None = None, path: str = "/", method: str = "GET"):
	"""A shopper's request: the address they opened and the cookies their browser sent."""
	headers = {"Cookie": "; ".join(f"{key}={value}" for key, value in (cookies or {}).items())}
	environ = EnvironBuilder(path=path, query_string=query, method=method, headers=headers).get_environ()
	kept = {name: getattr(frappe.local, name, None) for name in ("request", "request_ip", "cookie_manager")}
	frappe.local.request, frappe.local.request_ip = Request(environ), "127.0.0.1"
	frappe.local.cookie_manager = CookieManager()
	try:
		yield frappe.local.cookie_manager
	finally:
		for name, value in kept.items():
			setattr(frappe.local, name, value)


class TestLinkIsRemembered(IntegrationTestCase):
	def test_a_partner_code_in_the_address_is_kept_for_a_day(self):
		with visiting("sp=ABC123&utm_source=mail") as manager:
			remember_link_codes()

		self.assertEqual(manager.cookies[PARTNER_COOKIE]["value"], "ABC123")
		self.assertEqual(manager.cookies[PARTNER_COOKIE]["max_age"], LINK_MAX_AGE)
		self.assertNotIn(CODE_COOKIE, manager.cookies)

	def test_a_discount_code_is_kept_whichever_name_the_link_gives_it(self):
		for param in ("coupon", "cc", "discount"):
			with self.subTest(param=param), visiting(f"{param}=SPRING10") as manager:
				remember_link_codes()
				self.assertEqual(manager.cookies[CODE_COOKIE]["value"], "SPRING10")

	def test_what_is_not_a_page_of_the_shop_keeps_nothing(self):
		for path, method in (("/api/method/frappe.ping", "GET"), ("/app/sales-order", "GET"), ("/", "POST")):
			with self.subTest(path=path, method=method):
				with visiting("sp=ABC&coupon=X", path=path, method=method) as manager:
					remember_link_codes()
				self.assertEqual(manager.cookies, {})

	def test_a_page_of_the_shop_whose_name_starts_like_the_desk_keeps_the_code(self):
		for path in ("/apparel", "/apple-pie/red"):
			with self.subTest(path=path), visiting("coupon=SPRING10", path=path) as manager:
				remember_link_codes()
				self.assertEqual(manager.cookies[CODE_COOKIE]["value"], "SPRING10")

	def test_the_cookie_cannot_be_read_by_a_script_of_the_page(self):
		with visiting("coupon=SPRING10&sp=ABC") as manager:
			remember_link_codes()

		self.assertTrue(manager.cookies[CODE_COOKIE]["httponly"])
		self.assertTrue(manager.cookies[PARTNER_COOKIE]["httponly"])

	def test_a_code_with_a_space_or_a_percent_sign_is_read_back_from_its_cookie(self):
		with visiting(cookies={CODE_COOKIE: quote("SPRING 10%")}):
			self.assertEqual(
				referral_links.get_link_value(referral_links.CODE_PARAMS, CODE_COOKIE), "SPRING 10%"
			)

	def test_a_code_too_long_to_be_one_is_not_kept(self):
		with visiting(f"coupon={'X' * 200}") as manager:
			remember_link_codes()

		self.assertEqual(manager.cookies, {})

	def test_a_page_without_a_code_keeps_nothing(self):
		with visiting("page=2") as manager:
			remember_link_codes()

		self.assertEqual(manager.cookies, {})


class TestPartnerOfTheLink(OfflineCase):
	def make_partner(self, code: str) -> str:
		territory = frappe.db.get_value("Territory", {"is_group": 0}) or "All Territories"
		partner = frappe.get_doc(
			{
				"doctype": "Sales Partner",
				"partner_name": f"ZZ Partner {code}",
				"partner_type": "Channel Partner",
				"territory": territory,
				"commission_rate": 5,
				"referral_code": code,
				# A theme makes a partner's address mandatory.
				"email_id": f"{code.lower()}@example.com",
			}
		)
		return partner.insert().name

	def test_the_order_is_credited_to_the_partner_whose_code_the_buyer_came_with(self):
		partner = self.make_partner("ZZLINKP1")

		with visiting(cookies={PARTNER_COOKIE: "ZZLINKP1"}):
			_result, order = self.check_out(TRANSFER)

		self.assertEqual((order.sales_partner, order.commission_rate), (partner, 5))

	def test_the_code_of_the_address_counts_as_much_as_the_one_a_page_before_kept(self):
		partner = self.make_partner("ZZLINKA1")

		with visiting("sp=ZZLINKA1"):
			_result, order = self.check_out(TRANSFER)

		self.assertEqual(order.sales_partner, partner)

	def test_a_code_the_shop_does_not_know_credits_nobody(self):
		with visiting(cookies={PARTNER_COOKIE: "ZZNOBODY"}):
			_result, order = self.check_out(TRANSFER)

		self.assertFalse(order.sales_partner)

	def test_without_a_link_the_order_has_no_partner(self):
		self.make_partner("ZZLINKI1")

		_result, order = self.check_out(TRANSFER)

		self.assertFalse(order.sales_partner)

	def test_the_partner_is_looked_up_by_code_only(self):
		partner = self.make_partner("ZZLINKC1")

		with visiting(cookies={PARTNER_COOKIE: partner}):
			self.assertIsNone(referral_links.get_link_partner())


class TestCodeOfTheLink(MarketCartTestCase):
	def setUp(self):
		super().setUp()
		# The limit of the code field counts by address for an hour, past runs of this file included.
		counter = frappe.cache.make_key(f"rl:{CODE_FIELD_COUNTER}:127.0.0.1") + b":3600"
		frappe.cache.delete(counter)
		self.addCleanup(frappe.cache.delete, counter)
		frappe.local.flags.pop("commit", None)
		self.addCleanup(frappe.local.flags.pop, "commit", None)

	def applied_codes(self) -> list[str]:
		states = cart_sdk.get_priced_cart()["discount_codes"]
		return [state["code"].upper() for state in states if state["applied"]]

	def test_the_code_goes_on_the_cart_the_page_opens_and_is_forgotten(self):
		item = self.item("LINKCODE")
		code = self.make_code(item)
		self.sign_in_shopper()
		self.add(item)

		with visiting(f"coupon={code}") as manager:
			apply_link_code()

		self.assertEqual(self.applied_codes(), [code.upper()])
		self.assertTrue(frappe.local.flags.commit)
		self.assertIn(CODE_COOKIE, manager.to_delete)

	def test_the_cart_and_the_checkout_of_every_theme_put_the_code_on_the_cart(self):
		item = self.item("LINKPAGE")
		code = self.make_code(item)
		for theme in ("commera_standard", "shop_default_theme"):
			for page in ("cart", "checkout"):
				with self.subTest(theme=theme, page=page):
					self.sign_in_shopper()
					self.add(item)
					path = frappe.get_app_path("commera", "themes", theme)
					controller = load_page_controller([path], f"pages/cart/{page}.html")
					with visiting(cookies={CODE_COOKIE: code}, path=f"/{page}") as manager:
						# The older theme sends a cart whose checkout was never started back to /cart.
						with suppress(frappe.Redirect):
							controller.get_context(frappe._dict())
					self.assertEqual(self.applied_codes(), [code.upper()])
					self.assertIn(CODE_COOKIE, manager.to_delete)

	def test_a_code_kept_from_an_earlier_page_waits_for_the_first_line(self):
		item = self.item("LINKWAIT")
		code = self.make_code(item)
		self.sign_in_shopper()

		with visiting(cookies={CODE_COOKIE: code}) as manager:
			apply_link_code()
		self.assertNotIn(CODE_COOKIE, manager.to_delete)  # not forgotten: there was no cart to put it on

		self.add(item)
		with visiting(cookies={CODE_COOKIE: code}):
			apply_link_code()
		self.assertEqual(self.applied_codes(), [code.upper()])

	def test_a_code_the_shop_refuses_leaves_the_page_and_the_cart_as_they_were(self):
		item = self.item("LINKBAD")
		self.sign_in_shopper()
		self.add(item)

		with visiting("coupon=ZZNOSUCHCODE") as manager:
			apply_link_code()

		self.assertFalse(frappe.local.flags.get("commit"))
		self.assertEqual(self.applied_codes(), [])
		self.assertIn(CODE_COOKIE, manager.to_delete)

	def test_a_link_and_the_code_field_share_the_same_thirty_tries_an_hour(self):
		item = self.item("LINKRATE")
		self.sign_in_shopper()
		self.add(item)

		with visiting(method="POST") as _manager, patch.object(server_cart, "get_open_checkout_summary"):
			with patch.object(cart_sdk, "add_discount_code", return_value={}):
				for _ in range(30):
					server_cart.apply_discount_code("ZZNOSUCHCODE")
				with self.assertRaises(frappe.RateLimitExceededError):
					referral_links.add_counted_code("ZZNOSUCHCODE")
