# //// Neoffice — added file (no upstream equivalent): the buyer's pages of the partner API, and the visitor's request of a business account.
"""What a buyer sees of the partner API in their account, who may reach it, and how a visitor asks for a business account.
Three identities: a visitor, an ordinary customer account, a business (pro) account."""

import json
import re
from unittest import mock

import frappe
from werkzeug.wrappers import Response

from commera import account_menu, guest_gates, shop, shop_chrome
from commera.api.admin import partner_api as merchant
from commera.api.storefront import partner_api as customer_side
from commera.b2b import visitor_request
from commera.commera_b2b.partner_api import access, key_response
from commera.localization import url
from commera.shop_themes.doctype.shop_theme.shop_theme import render_theme_context
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import DEFAULT_ROUTES
from commera.shop_themes.theme_resolver import ThemePageRenderer
from commera.tests.builder_header_support import without_builder_header
from commera.tests.test_account_menu import portal_rows
from commera.tests.test_partner_api import PartnerCase

PRO = {"commera_b2b_status": "Approved"}
ORDINARY = {"commera_b2b_status": ""}
# Every table that could hold a secret: the site's logs, its journals and the versions of its documents.
PLACES = {
	"tabVersion": ("data",),
	"tabError Log": ("error", "method"),
	"tabActivity Log": ("subject", "content"),
	"tabAccess Log": ("filters", "columns", "method", "report_name"),
	"tabCommera Partner Call": ("route", "method", "status_text"),
	"tabComment": ("content",),
}


def starter_theme():
	starter = frappe.get_app_path("commera", "themes", "commera_standard")
	theme = {
		"theme_name": "Commera Standard",
		"theme_type": "Sections",
		"names": ["Commera Standard"],
		"dirs": [starter],
		"apps": {"Commera Standard": "commera"},
		"settings_doctype": None,
	}
	return starter, theme


def render_page(template, requires_auth=True):
	"""The page of the starter theme as the current user gets it: (status, html)."""
	starter, theme = starter_theme()
	with render_theme_context(theme), without_builder_header():
		renderer = ThemePageRenderer(template)
		renderer.theme_dirs = [starter]
		renderer.template_path = f"pages/{template}.html"
		renderer.requires_auth = requires_auth
		response = renderer.render()
		return response.status_code, response.get_data(as_text=True)


class AccountPagesCase(PartnerCase):
	def as_a_pro_account(self, customer=None):
		self.of_the_buyer(**PRO)

	def as_an_ordinary_account(self):
		self.of_the_buyer(**ORDINARY)

	def without_an_access(self):
		frappe.delete_doc(access.DOCTYPE, self.customer, force=True)

	def put(self, state):
		"""The buyer's access in one of its states, started from nothing."""
		self.without_an_access()
		if state == "none":
			return
		self.as_a_pro_account()
		with self.as_user(self.buyer):
			customer_side.request_partner_access("Sync my stock", "100 a day", 1)
		if state == "requested":
			return
		with self.as_user(self.merchant):
			if state == "refused":
				merchant.refuse_partner_access(self.customer, "not now")
				return
			merchant.give_partner_access(self.customer, scope_orders=1)
			if state == "suspended":
				merchant.suspend_partner_access(self.customer, "late payment")

	def with_a_key(self):
		with self.as_user(self.buyer):
			return customer_side.create_partner_key()["key"]

	def page(self, user, template="account/api_access"):
		with self.as_user(user):
			return render_page(template)


class TestWhoMayUseTheApiPages(AccountPagesCase):
	def test_an_ordinary_account_reaches_nothing_of_the_api_even_by_a_direct_call(self):
		self.without_an_access()
		self.as_an_ordinary_account()
		calls = (
			(customer_side.get_partner_access, ()),
			(customer_side.request_partner_access, ("Sync", "", 0)),
			(customer_side.create_partner_key, ()),
			(customer_side.delete_partner_key, ()),
		)
		for call, arguments in calls:
			with (
				self.subTest(call=call.__name__),
				self.as_user(self.buyer),
				self.assertRaises(frappe.PermissionError),
			):
				call(*arguments)
		self.assertIsNone(access.get(self.customer))

	def test_a_pro_account_asks_and_what_it_wants_to_send_is_kept(self):
		self.without_an_access()
		self.as_a_pro_account()
		with self.as_user(self.buyer):
			state = customer_side.request_partner_access("Sync my stock", "100 a day", 1)
		self.assertEqual(state["access"]["status"], "Requested")
		# the shop reads it in the request, where it already reads the use case
		self.assertEqual(state["access"]["use_case"], "Sync my stock\nI also want to send orders.")
		self.assertFalse(state["access"]["scope_send_orders"])  # asking does not give

	def test_a_request_that_does_not_ask_to_send_orders_says_so(self):
		self.without_an_access()
		self.as_a_pro_account()
		with self.as_user(self.buyer):
			state = customer_side.request_partner_access("Read my prices", "")
		self.assertEqual(state["access"]["use_case"], "Read my prices")

	def test_a_refused_request_says_what_to_change_in_words_that_reach_the_page(self):
		"""A message is shown as markup: a sign written as it is would be lost, and the sentence with it."""
		self.without_an_access()
		self.as_a_pro_account()
		for use_case, volume, said in (
			("<script>alert(1)</script> hello", "", "without the less-than and greater-than signs"),
			("Hello", "> 100", "without the less-than and greater-than signs"),
			("a" * 501, "", "500 characters at most"),
		):
			with (
				self.subTest(use_case=use_case[:20]),
				self.as_user(self.buyer),
				self.assertRaisesRegex(frappe.ValidationError, said) as refused,
			):
				customer_side.request_partner_access(use_case, volume)
			self.assertNotRegex(str(refused.exception), "[<>]")
		self.assertIsNone(access.get(self.customer))

	def test_a_holder_of_an_access_keeps_it_when_the_account_is_no_longer_a_pro_one(self):
		self.as_an_ordinary_account()
		with self.as_user(self.buyer):
			self.assertEqual(customer_side.get_partner_access()["access"]["status"], "Active")

	def test_the_menu_offers_the_api_to_a_pro_account_or_a_holder_when_it_is_open(self):
		self.enterContext(mock.patch.object(account_menu, "shop_account_is_on", return_value=True))
		self.enterContext(mock.patch.object(account_menu, "get_portal_items", side_effect=portal_rows))
		entry = url("/account/api-access")

		def routes(user):
			with self.as_user(user):
				return [item["route"] for item in account_menu.get_account_menu()]

		self.without_an_access()
		self.as_an_ordinary_account()
		self.assertNotIn(entry, routes(self.buyer))  # an ordinary account, no access
		self.as_a_pro_account()
		self.assertIn(entry, routes(self.buyer))  # a pro account
		self.as_an_ordinary_account()
		with self.as_user(self.merchant):
			merchant.give_partner_access(self.customer)
		self.assertIn(entry, routes(self.buyer))  # the shop gave an access
		self.as_a_pro_account()
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(0)
		self.assertNotIn(entry, routes(self.buyer))  # the shop switched the API off
		self.assertEqual(routes("Guest"), [])  # a visitor has no menu at all

	def test_the_entry_is_labelled_for_what_it_is(self):
		self.enterContext(mock.patch.object(account_menu, "shop_account_is_on", return_value=True))
		self.enterContext(mock.patch.object(account_menu, "get_portal_items", side_effect=portal_rows))
		self.as_a_pro_account()
		with self.as_user(self.buyer):
			labels = {item["route"]: item["label"] for item in account_menu.get_account_menu()}
		self.assertEqual(labels[url("/account/api-access")], "API access")

	def test_the_pages_are_routes_of_the_shop(self):
		routes = {route["template_path"]: route for route in DEFAULT_ROUTES}
		api_page = routes["pages/account/api_access.html"]
		self.assertTrue(re.match(api_page["url_pattern"], "account/api-access"))
		self.assertEqual(api_page["requires_auth"], 1)
		request_page = routes["pages/b2b/request.html"]
		self.assertTrue(re.match(request_page["url_pattern"], "b2b/request"))
		# a visitor asks without an account: the page checks who reads it, the resolver does not refuse him
		self.assertEqual(request_page["requires_auth"], 0)


class TestTheApiPage(AccountPagesCase):
	def test_each_state_shows_its_own_card_and_nothing_of_the_others(self):
		self.as_a_pro_account()
		states = {
			"none": ("Request access", ("Create my key", "Replace the key", "Write to the shop")),
			"requested": ("is with the shop", ("Request access", "Create my key", "Replace the key")),
			"refused": ("was not accepted", ("Create my key", "Replace the key", "Write to the shop")),
			"suspended": ("suspended your access", ("Request access", "Create my key", "Replace the key")),
		}
		for state, (shown, hidden) in states.items():
			with self.subTest(state=state):
				self.put(state)
				status, html = self.page(self.buyer)
				self.assertEqual(status, 200)
				self.assertIn(shown, html)
				for text in hidden:
					self.assertNotIn(text, html)

	def test_a_refused_buyer_may_ask_again(self):
		self.put("refused")
		status, html = self.page(self.buyer)
		self.assertIn("Request access", html)
		self.assertIn("not now", html)  # the shop's note

	def test_an_access_with_no_key_yet_offers_to_make_it_and_says_it_shows_once(self):
		self.put("active")
		status, html = self.page(self.buyer)
		self.assertIn("Create my key", html)
		self.assertIn("It is shown once", html)
		self.assertNotIn("Replace the key", html)

	def test_the_card_of_a_key_names_it_by_its_start_and_never_by_its_secret(self):
		secret = self.keys["A"].split(".")[1]
		key_id = access.describe(self.customer)["key_id"]
		status, html = self.page(self.buyer)
		self.assertEqual(status, 200)
		self.assertIn(key_id, html)
		self.assertNotIn(secret, html)
		self.assertIn("Replace the key", html)
		self.assertIn("Delete the key", html)
		self.assertIn(frappe.utils.get_url("/partner/v1"), html)
		self.assertIn("X-API-Key", html)

	def test_what_the_key_allows_follows_what_the_shop_gave(self):
		self.change(self.customer, scope_orders=1, scope_send_orders=1, scope_stock=0)
		_, html = self.page(self.buyer)
		self.assertIn("Read your orders", html)
		self.assertIn("Send orders", html)
		self.assertNotIn("Read the stock", html)
		self.change(self.customer, scope_orders=0, scope_send_orders=0, scope_stock=1)
		_, html = self.page(self.buyer)
		self.assertNotIn("Read your orders", html)
		self.assertNotIn("Send orders", html)
		self.assertIn("Read the stock", html)

	def test_the_limits_of_the_access_are_said(self):
		self.change(self.customer, calls_per_minute=12, calls_per_day=3400)
		_, html = self.page(self.buyer)
		self.assertIn("12 calls a minute", html)
		self.assertIn(
			f"{frappe.utils.fmt_money(3400, precision=0)} a day", html
		)  # as the shop writes its numbers

	def test_the_state_is_said_beside_the_title(self):
		_, html = self.page(self.buyer)
		self.assertRegex(html, r"API access</h1>\s*<span[^>]*rounded-full[^>]*>Active</span>")

	def test_the_page_is_not_found_where_the_account_may_not_have_it(self):
		self.as_an_ordinary_account()
		self.without_an_access()
		self.assertEqual(self.page(self.buyer)[0], 404)  # an ordinary account without an access
		self.as_a_pro_account()
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(0)
		self.assertEqual(self.page(self.buyer)[0], 404)  # the API is shut on this shop
		with self.as_user(self.merchant):
			merchant.save_partner_api_settings(1)
		self.assertEqual(self.page(self.buyer)[0], 200)

	def test_a_visitor_is_sent_to_sign_in_not_shown_the_page(self):
		with self.as_user("Guest"), self.assertRaises((frappe.Redirect, frappe.PermissionError)):
			render_page("account/api_access")


class TestTheKeyIsShownOnce(AccountPagesCase):
	def test_the_secret_comes_back_once_and_the_page_never_carries_it(self):
		secret = self.with_a_key().split(".")[1]
		_, html = self.page(self.buyer)
		self.assertNotIn(secret, html)
		with self.as_user(self.buyer):
			self.assertNotIn(secret, json.dumps(customer_side.get_partner_access()))

	def test_the_window_of_the_key_keeps_the_focus_so_that_its_tick_box_ticks(self):
		self.put("active")
		_, html = self.page(self.buyer)
		panel = re.search(r'<div[^>]*x-trap\.noscroll="key_open"[^>]*>', html).group(0)
		self.assertIn('tabindex="-1"', panel)

	def test_the_window_shows_the_whole_key_letter_by_letter(self):
		self.put("active")
		_, html = self.page(self.buyer)
		# a one-line field cut a key of 57 characters, and the theme had no face for code: `font-mono` drew nothing
		self.assertRegex(html, r'<textarea[^>]*x-ref="key"[^>]*break-all[^>]*font-mono')
		with open(
			frappe.get_app_path("commera", "public", "themes", "commera_standard", "tailwind.output.css")
		) as sheet:
			self.assertRegex(sheet.read(), r"\.font-mono\{font-family:[^}]*monospace")

	def test_the_secret_is_in_no_log_no_journal_no_version_the_site_keeps(self):
		secret = self.with_a_key().split(".")[1]
		self.page(self.buyer)
		for table, columns in PLACES.items():
			if not frappe.db.table_exists(table.removeprefix("tab")):
				continue
			for column in columns:
				if not frappe.db.has_column(table.removeprefix("tab"), column):
					continue
				with self.subTest(table=table, column=column):
					found = frappe.db.sql(
						f"select count(*) from `{table}` where `{column}` like %s", f"%{secret}%"
					)
					self.assertEqual(found[0][0], 0)

	def test_the_answer_that_makes_a_key_is_stored_by_no_browser_and_no_proxy(self):
		for path in (
			"/api/method/commera.api.storefront.partner_api.create_partner_key",
			"/api/v2/method/commera.api.storefront.partner_api.create_partner_key",
		):
			with self.subTest(path=path):
				response = Response("{}")
				key_response.keep_a_key_out_of_caches(response, mock.Mock(path=path, method="POST"))
				self.assertEqual(response.headers["Cache-Control"], "no-store")

	def test_the_other_answers_are_left_as_they_are(self):
		response = Response("{}")
		key_response.keep_a_key_out_of_caches(
			response, mock.Mock(path="/api/v2/method/commera.api.storefront.cart.get_cart", method="GET")
		)
		self.assertNotIn("Cache-Control", response.headers)

	def test_the_hook_is_registered(self):
		hooks = frappe.get_hooks("after_request")
		self.assertIn("commera.commera_b2b.partner_api.key_response.keep_a_key_out_of_caches", hooks)

	def test_a_new_key_stops_the_old_one_and_a_deleted_key_stops_every_call(self):
		first = self.with_a_key()
		second = self.with_a_key()
		self.assertNotEqual(first, second)
		with self.assertRaises(access.ApiError):
			access.authenticate(first)
		self.assertEqual(access.authenticate(second).customer, self.customer)
		with self.as_user(self.buyer):
			state = customer_side.delete_partner_key()
		self.assertEqual(state["access"]["key_id"], "")
		with self.assertRaises(access.ApiError):
			access.authenticate(second)


class TestTheBuyerIsTold(AccountPagesCase):
	def decided(self, action, *arguments):
		with (
			mock.patch("frappe.sendmail") as sendmail,
			self.as_user(self.merchant),
		):
			action(self.customer, *arguments)
		return sendmail

	def test_the_buyer_who_asked_reads_each_answer_of_the_shop(self):
		self.put("requested")
		buyer = frappe.db.get_value(access.DOCTYPE, self.customer, "requested_by")
		given = self.decided(merchant.give_partner_access)
		suspended = self.decided(merchant.suspend_partner_access, "late payment")
		resumed = self.decided(merchant.resume_partner_access)
		for name, sendmail in (("given", given), ("suspended", suspended), ("resumed", resumed)):
			with self.subTest(name):
				sendmail.assert_called_once()
				self.assertEqual(sendmail.call_args.kwargs["recipients"], [buyer])
		self.assertIn("late payment", suspended.call_args.kwargs["message"])

	def test_a_refusal_is_told_with_its_note(self):
		self.put("requested")
		sendmail = self.decided(merchant.refuse_partner_access, "not now")
		sendmail.assert_called_once()
		self.assertIn("not now", sendmail.call_args.kwargs["message"])

	def test_no_message_carries_a_key(self):
		self.put("requested")
		sendmail = self.decided(merchant.give_partner_access)
		self.assertNotRegex(sendmail.call_args.kwargs["message"], r"cmk_[0-9a-f]{12}")

	def test_an_access_nobody_asked_for_sends_no_message(self):
		self.without_an_access()
		sendmail = self.decided(merchant.give_partner_access)
		sendmail.assert_not_called()


class TestAVisitorAsksForAProAccount(AccountPagesCase):
	def setUp(self):
		super().setUp()
		self.enterContext(mock.patch.object(visitor_request, "theme_installed", return_value=True))

	def visitor(self, template):
		with self.as_user("Guest"):
			return render_page(template, requires_auth=False)

	def test_the_form_asks_what_the_register_form_asks(self):
		status, html = self.visitor("b2b/request")
		self.assertEqual(status, 200)
		for name in (
			"company_name",
			"tax_id",
			"website",
			"first_name",
			"last_name",
			"email",
			"phone",
			"address_line1",
			"house_number",
			"pincode",
			"city",
			"country",
			"message",
		):
			self.assertRegex(html, rf'name="{name}"')
		self.assertIn("Request a pro account", html)
		self.assertIn("pro_account_request", html)

	def test_the_countries_are_named_in_the_visitors_language_and_stored_by_their_name(self):
		with mock.patch(
			"commera.sdk.shop._", side_effect=lambda text: {"Switzerland": "Suisse"}.get(text, text)
		):
			_, html = self.visitor("b2b/request")
		self.assertIn('<option value="Switzerland">Suisse</option>', html)

	def test_a_page_says_when_the_cart_is_closed_to_its_reader(self):
		for business, closed in ((True, True), (False, False)):
			with (
				self.subTest(business=business),
				mock.patch.object(shop, "is_business_only", return_value=business),
			):
				_, html = self.visitor("account/login")
				self.assertEqual('data-cart="closed"' in html, closed)
				# the bar of the site's header reads the cart too
				with self.as_user("Guest"):
					self.assertIs(shop_chrome.get_bridge()["cart_closed"], closed)

	def test_the_form_never_asks_whether_an_address_has_an_account(self):
		_, html = self.visitor("b2b/request")
		self.assertNotRegex(html, r"(?i)already (registered|exists)|is already in use|exists_email")

	def test_no_form_where_the_theme_that_files_the_requests_is_missing(self):
		with mock.patch.object(visitor_request, "theme_installed", return_value=False):
			self.assertEqual(self.visitor("b2b/request")[0], 404)

	def test_a_signed_in_customer_is_sent_to_the_page_that_asks_for_them(self):
		with self.as_user(self.buyer), self.assertRaises(frappe.Redirect):
			render_page("b2b/request", requires_auth=False)

	def test_a_shop_for_businesses_tells_a_visitor_it_is_reserved_and_offers_the_request(self):
		with mock.patch.object(shop, "is_business_only", return_value=True):
			_, html = self.visitor("account/login")
		self.assertIn("Reserved for professionals", html)
		self.assertIn("No account yet?", html)
		self.assertIn("Request a pro account", html)
		self.assertIn(url("/b2b/request"), html)
		self.assertNotIn("Create an account", html)  # such a shop does not sign a visitor up

	def test_a_shop_for_businesses_that_shows_no_price_promises_none_after_the_sign_in(self):
		for shown, said in (
			(guest_gates.PRICES_NOBODY, "This shop does not show its prices online."),
			(guest_gates.PRICES_SIGNED_IN, "Prices and ordering need an approved account."),
		):
			with (
				self.subTest(shown=shown),
				mock.patch.object(shop, "is_business_only", return_value=True),
				mock.patch.object(guest_gates, "get_prices_shown", return_value=shown),
			):
				_, html = self.visitor("account/login")
				self.assertIn(said, html)
				self.assertEqual("Prices and ordering" in html, shown == guest_gates.PRICES_SIGNED_IN)

	def test_an_ordinary_shop_keeps_its_sign_up_and_shows_no_wall(self):
		with mock.patch.object(shop, "is_business_only", return_value=False):
			_, html = self.visitor("account/login")
		self.assertNotIn("Reserved for professionals", html)
		self.assertNotIn("Request a pro account", html)
		self.assertIn("Create an account", html)

	def test_the_request_is_offered_only_where_it_can_be_filed(self):
		with (
			mock.patch.object(shop, "is_business_only", return_value=True),
			mock.patch.object(visitor_request, "theme_installed", return_value=False),
		):
			_, html = self.visitor("account/login")
		self.assertIn("Reserved for professionals", html)
		self.assertNotIn("Request a pro account", html)
