# //// Neoffice — added file (no upstream equivalent). The old shop's links that carry a code (referral_links.py).
"""`?sp=` credits a sales partner on the order; `?coupon=`, `?cc=` and `?discount=` put a code on the cart."""

from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import quote

import frappe
from frappe.auth import CookieManager
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_jenv
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import referral_links
from commera.api import server_cart
from commera.api.payments import generate_quotation_for_cart
from commera.cart_charges import get_priced_checkout_summary
from commera.commera_b2b.offline import TRANSFER
from commera.core import get_cart_quotation
from commera.referral_links import (
	CODE_COOKIE,
	CODE_FIELD_COUNTER,
	LINK_MAX_AGE,
	PARTNER_COOKIE,
	TOLD_COOKIE,
	apply_link_code,
	get_link_code_refusal,
	remember_link_codes,
)
from commera.sdk import cart as cart_sdk
from commera.shop_themes.theme_resolver import get_theme_environment, load_page_controller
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
		for flag in ("commit", "commera_link_refusal"):
			frappe.local.flags.pop(flag, None)
			self.addCleanup(frappe.local.flags.pop, flag, None)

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
					# The older theme sends a cart whose checkout was never started back to /cart.
					if (theme, page) == ("shop_default_theme", "checkout"):
						self.start_checkout()
					manager = self.open_page(theme, page, cookies={CODE_COOKIE: code})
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

	def test_a_cart_emptied_by_an_order_is_no_cart_to_put_the_code_on(self):
		item = self.item("LINKEMPTY")
		self.sign_in_shopper()
		line_id = self.add(item)["lines"][0]["line_id"]
		cart_sdk.remove_lines([line_id])

		with visiting("coupon=ZZNOSUCHCODE") as manager:
			apply_link_code()

		# Its summary is hidden, so nobody would read why.
		self.assertIsNone(get_link_code_refusal())
		self.assertNotIn(CODE_COOKIE, manager.to_delete)

	def test_every_name_of_the_code_and_every_page_of_the_shop_say_why_it_is_refused(self):
		item = self.item("LINKWHY")
		self.sign_in_shopper()
		self.add(item)
		with visiting(method="POST"), self.assertRaises(frappe.ValidationError) as typed:
			server_cart.apply_discount_code("zznosuchcode")
		frappe.clear_messages()
		expected = {"code": "zznosuchcode", "reason": str(typed.exception)}

		for query, cookies in (
			("coupon=zznosuchcode", {}),
			("cc=zznosuchcode", {}),
			("discount=zznosuchcode", {}),
			("", {CODE_COOKIE: "zznosuchcode"}),  # a link to any other page of the shop
		):
			with self.subTest(query=query, cookies=cookies):
				frappe.local.flags.pop("commera_link_refusal", None)
				with visiting(query, cookies=cookies, path="/cart"):
					apply_link_code()
				self.assertEqual(get_link_code_refusal(), expected)

	def test_the_cart_and_the_checkout_of_every_theme_draw_the_reason(self):
		item = self.item("LINKDRAW")
		self.sign_in_shopper()
		self.add(item)
		self.start_checkout()
		for theme, page in (
			("commera_standard", "cart"),
			("commera_standard", "checkout"),
			("shop_default_theme", "cart"),
			("shop_default_theme", "checkout"),
		):
			with self.subTest(theme=theme, page=page):
				frappe.local.flags.pop("commera_link_refusal", None)
				self.open_page(theme, page, query="coupon=ZZ'NO<b>CODE")
				drawn = self.draw_refusal(theme)
				self.assertIn("ZZ\\u0027NO\\u003cB\\u003eCODE", drawn)
				self.assertNotIn("<b>", drawn.lower())

	def test_the_reason_is_told_once_to_a_shopper_who_goes_back_to_the_page_of_the_link(self):
		item = self.item("LINKONCE")
		self.sign_in_shopper()
		self.add(item)
		with visiting(cookies={CODE_COOKIE: "ZZNOSUCHCODE"}) as manager:
			apply_link_code()
		self.assertTrue(get_link_code_refusal())
		told = {TOLD_COOKIE: manager.cookies[TOLD_COOKIE]["value"]}

		# The page of the link keeps the code again: the cart does not say it a second time.
		frappe.local.flags.pop("commera_link_refusal", None)
		with visiting(cookies={CODE_COOKIE: "ZZNOSUCHCODE", **told}) as manager:
			apply_link_code()
		self.assertIsNone(get_link_code_refusal())
		self.assertIn(CODE_COOKIE, manager.to_delete)

		# Another reason has not been read yet.
		with visiting(cookies={CODE_COOKIE: "ZZNOSUCHCODE", **told}):
			refusal = frappe.ValidationError("Too late.")
			with patch.object(referral_links, "add_counted_code", side_effect=refusal):
				apply_link_code()
		self.assertEqual(get_link_code_refusal(), {"code": "ZZNOSUCHCODE", "reason": "Too late."})

		# A link opened on the cart itself is a question of its own, and so is another code.
		for query, cookies in (("coupon=ZZNOSUCHCODE", told), ("", {CODE_COOKIE: "ZZOTHER", **told})):
			with self.subTest(query=query), visiting(query, cookies=cookies):
				frappe.local.flags.pop("commera_link_refusal", None)
				apply_link_code()
				self.assertTrue(get_link_code_refusal())

	def test_a_code_the_cart_already_holds_is_not_refused(self):
		item = self.item("LINKHELD")
		code = self.make_code(item)
		self.sign_in_shopper()
		self.add(item)
		cart_sdk.add_discount_code(code)

		with visiting(f"coupon={code.lower()}") as manager:
			with patch.object(referral_links, "add_counted_code") as tried:
				apply_link_code()

		tried.assert_not_called()
		self.assertIsNone(get_link_code_refusal())
		self.assertIn(CODE_COOKIE, manager.to_delete)

	def test_a_failure_of_ours_asks_to_try_again(self):
		item = self.item("LINKFAIL")
		self.sign_in_shopper()
		self.add(item)

		with visiting("cc=SPRING10"), patch.object(frappe, "log_error") as logged:
			with patch.object(referral_links, "add_counted_code", side_effect=RuntimeError):
				apply_link_code()

		logged.assert_called_once()
		self.assertEqual(
			get_link_code_refusal(),
			{"code": "SPRING10", "reason": frappe._("Something went wrong, please try again.")},
		)

	def test_a_shopper_sent_from_the_checkout_to_the_cart_reads_it_there(self):
		item = self.item("LINKSENT")
		self.sign_in_shopper()
		self.add(item)  # no checkout started: the older theme's checkout sends them to the cart

		browser = {}
		with self.assertRaises(frappe.Redirect):
			self.open_page("shop_default_theme", "checkout", query="coupon=ZZNOSUCHCODE", cookies=browser)
		self.assertIsNone(get_link_code_refusal())

		self.open_page("shop_default_theme", "cart", cookies=browser)
		self.assertTrue(get_link_code_refusal())

	def test_a_cart_page_that_leaves_for_the_checkout_lets_the_checkout_say_it(self):
		item = self.item("LINKLEAVES")
		self.sign_in_shopper()
		self.add(item)
		self.start_checkout()
		self.addCleanup(frappe.form_dict.pop, "checkout", None)
		frappe.form_dict["checkout"] = "1"

		browser = {}
		self.open_page("shop_default_theme", "cart", "checkout=1&discount=ZZNOSUCHCODE", browser)
		self.assertIsNone(get_link_code_refusal())

		self.open_page("shop_default_theme", "checkout", cookies=browser)
		self.assertTrue(get_link_code_refusal())

	def test_a_code_worth_nothing_in_the_market_the_cart_moves_to_says_so(self):
		item, elsewhere = self.item("LINKMOVES", market_sale=300), self.item("LINKELSEWHERE")
		code = self.make_code(elsewhere)
		self.sign_in_shopper()
		self.add(item, elsewhere)

		with self.in_market(), visiting(f"coupon={code}"):
			apply_link_code()

		self.assertEqual(self.stored_cart().discount_codes or "", "")
		told = get_link_code_refusal()
		self.assertIn(frappe._("The code {0} was removed.").format(code.upper()), told["reason"])
		self.assertIn("Nothing in your cart qualifies", told["reason"])

	def test_the_older_checkout_draws_the_total_the_code_of_the_link_leaves(self):
		item = self.item("LINKTOTAL")
		code = self.make_code(item)
		self.sign_in_shopper()
		self.add(item)
		self.start_checkout()
		before, after = frappe._dict(), frappe._dict()

		self.open_page("shop_default_theme", "checkout", context=before)
		self.open_page("shop_default_theme", "checkout", query=f"coupon={code}", context=after)

		self.assertLess(after.cart_payable_total, before.cart_payable_total)
		charged = get_priced_checkout_summary(get_cart_quotation())["total"]
		self.assertEqual(after.cart_payable_total, charged)

	def test_a_checkout_about_to_be_drawn_again_keeps_the_code_for_the_page_that_stays(self):
		item, added = self.item("LINKAGAIN"), self.item("LINKADDED")
		self.sign_in_shopper()
		self.add(item)
		self.start_checkout()
		self.add(added)

		browser, context = {}, frappe._dict()
		self.open_page("shop_default_theme", "checkout", "coupon=ZZNOSUCHCODE", browser, context)
		self.assertTrue(context.cart_needs_refresh)
		self.assertIsNone(get_link_code_refusal())

		self.start_checkout()
		self.open_page("shop_default_theme", "checkout", cookies=browser)
		self.assertTrue(get_link_code_refusal())

	def start_checkout(self):
		generate_quotation_for_cart({})

	def open_page(self, theme: str, page: str, query: str = "", cookies: dict | None = None, context=None):
		"""The controller of a page of a theme, as the shopper's request runs it. `cookies` are those of their browser,
		which keeps what the answer sets and drops what it deletes."""
		path = frappe.get_app_path("commera", "themes", theme)
		controller = load_page_controller([path], f"pages/cart/{page}.html")
		cookies = {} if cookies is None else cookies
		with visiting(query, cookies=cookies, path=f"/{page}") as manager:
			remember_link_codes()
			try:
				controller.get_context(frappe._dict() if context is None else context)
			finally:
				cookies.update({name: cookie["value"] for name, cookie in manager.cookies.items()})
				for name in manager.to_delete:
					cookies.pop(name, None)
		return manager

	def draw_refusal(self, theme: str) -> str:
		"""What the theme's page tells its script of the refused code."""
		environment = get_theme_environment(get_jenv(), [frappe.get_app_path("commera", "themes", theme)])
		if theme == "commera_standard":
			source = '{% from "components/order_summary.html" import order_summary %}{{ order_summary() }}'
		else:
			source = '{% include "templates/includes/link-code.html" %}'
		return environment.from_string(source).render()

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
