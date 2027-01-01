# //// Neoffice — added file (no upstream equivalent)
"""A closed shop sells nothing, whoever asks and by whatever door, and what was begun before goes to its end: a visitor, a
signed-in customer and the team, on the pages and on the API; the website first, the old shop too."""

import inspect
from typing import ClassVar
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, get_datetime, now_datetime, set_request

from commera import account_menu, closure, guest_gates, shop
from commera.api.admin import takeover as takeover_api
from commera.commera_b2b.partner_api import renderer
from commera.commera_b2b.partner_api.renderer import ROUTES, PartnerApiRenderer
from commera.neo_storefront_access import guard_api_request
from commera.shop_themes import listing, sections
from commera.tests import test_payment_hooks as hooks
from commera.tests.guest_gate_support import (
	CUSTOMER,
	STAFF,
	VISITOR,
	GateCase,
	find_customer_methods,
	get_page_of_the_shop,
	set_gate,
)
from commera.tests.shop_support import use_shop
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_admin_shops import CLERK, MERCHANT, PROFILE, TITLE, ShopScreenCase
from commera.webshop_catalog import migration, preflight, takeover

WORDS = "We are counting our stock."
OUTSIDE = (VISITOR, CUSTOMER)
API = "commera.api.storefront."
# What the order names: the cart, the order, the request of a quote, and what tells the products.
ASKED_BY_ANYBODY = (
	f"{API}cart.add_lines",
	f"{API}cart.get_cart",
	f"{API}checkout.start_payment",
	f"{API}payment_fields.open_fields",
	f"{API}products.get_products",
	f"{API}quotes.request_quote",
	"commera.api.storefront.browser_checkout.initiate_checkout_with_mode",
)
ASKED_SIGNED_IN = (
	"commera.api.storefront.browser_checkout.generate_quotation_for_cart",
	"commera.www.cart.checkout.refresh_checkout_cart",
	f"{API}cart.adopt_cart",
	f"{API}reseller_catalogues.make_catalogue",
	f"{API}wholesale.request_quote",
)
# What the old shop's own pages call, beside ours for as long as it is installed.
OLD_SHOP = (
	"webshop.webshop.shopping_cart.cart.place_order",
	"webshop.webshop.shopping_cart.cart.request_for_quotation",
	"webshop.webshop.shopping_cart.cart.update_cart",
	"webshop.webshop.shopping_cart.offline_payment.place_offline_order",
	"webshop.controllers.payment_handler.create_payment_request",
	"webshop.controllers.payment_handler.handle_direct_order",
	"webshop.templates.pages.checkout.start_cart_intent",
	"webshop.templates.payments.paypal.create_paypal_payment_request",
	"webshop.webshop.utils.cart_helpers.update_cart",
)
STILL_ANSWERED = (
	"commera.commera_payment_gateways.api.handle_webhook",
	"commera.commera_payment_gateways.api.return_from_gateway",
	f"{API}account.list_orders",
	f"{API}auth.log_in",
	f"{API}invoices.open_fields",
	f"{API}invoices.start_payment",
	f"{API}orders.get_order_tracking",
	f"{API}papers.download_invoice",
	f"{API}quotes.accept_quote",
	f"{API}quotes.get_quote",
	f"{API}wholesale.start_quote_payment",
	"webshop.controllers.payment_handler.handle_payment_success",
	"webshop.templates.pages.checkout.cart_intent_state",
	"webshop.templates.pages.order.make_payment_request",
)
CLOSED_PAGES = (
	"/products",
	"/products.md",
	"/cart",
	"/cart/checkout",
	"/quick-order",
	"/llms.txt",
	"/feeds/google-merchant.xml",
	"/account/wishlist",
)
OPEN_PAGES = ("/", "/account/login", "/track-order")


def call(user: str, method: str, **values) -> None:
	"""The guard of the API, as Frappe runs it for a call of `method`."""
	frappe.set_user(user)
	with patch.dict(frappe.local.form_dict, {"cmd": method, **values}, clear=False):
		guard_api_request()


class ClosedShopCase(ShopScreenCase):
	def assert_closed(self, words: str = "") -> None:
		"""Everything that sells refuses whoever is outside, and answers the team."""
		for user in OUTSIDE:
			for path in CLOSED_PAGES:
				with self.subTest(user=user, path=path):
					answer = get_page_of_the_shop(user, path)
					self.assertEqual(answer.status_code, 503)
					self.assertIn(words, answer.get_data(as_text=True))
			for method in ASKED_BY_ANYBODY + (ASKED_SIGNED_IN if user == CUSTOMER else ()):
				with self.subTest(user=user, method=method):
					self.assertRaisesRegex(frappe.SessionStopped, words, call, user, method)
		for method in ASKED_BY_ANYBODY + ASKED_SIGNED_IN:
			with self.subTest(user=STAFF, method=method):
				call(STAFF, method)
		self.assertEqual(get_page_of_the_shop(STAFF, "/products").status_code, 200)

	def assert_open(self) -> None:
		for user in OUTSIDE:
			with self.subTest(user=user):
				self.assertEqual(get_page_of_the_shop(user, "/products").status_code, 200)
				call(user, f"{API}cart.add_lines")


class TestTheWebsiteComesFirst(ClosedShopCase):
	def test_a_website_offline_closes_its_shop(self):
		use_shop(self, website_online=0)
		self.assert_closed()

	def test_before_the_takeover_a_website_offline_leaves_the_old_shop_as_it_was(self):
		"""The mark « offline » was first put by a patch that read the home alone: a website whose home did not answer may have
		sold all along, and nobody decided to close it."""
		use_shop(self, enabled=1, website_online=0)
		with patch.object(takeover, "is_serving", return_value=True):
			self.assertIsNone(closure.find())
			for user in OUTSIDE:
				self.assertNotEqual(get_page_of_the_shop(user, "/all-products").status_code, 503)
				for method in OLD_SHOP:
					with self.subTest(user=user, method=method):
						call(user, method)
			for closing in ({"maintenance_mode": 1}, {"enabled": 0}, {"custom_shop_closed": 1}):
				with self.subTest(closing=closing):
					use_shop(self, **{"enabled": 1, "website_online": 0, **closing})
					self.assertIsNotNone(closure.find(), "what somebody decided still closes it")

	def test_a_website_in_maintenance_closes_its_shop_and_says_its_own_words(self):
		use_shop(self, website_online=1, maintenance_mode=1, maintenance_message=WORDS)
		self.assert_closed(WORDS)

	def test_the_shop_of_a_website_online_is_open(self):
		use_shop(self, website_online=1, maintenance_mode=0)
		self.assert_open()

	def test_the_veil_of_the_old_shop_over_the_whole_website_closes_the_shop_too(self):
		veil = frappe._dict(maintenance_website=1, maintenance_message=WORDS)
		read = frappe.get_cached_doc
		self.addCleanup(patch.stopall)
		patch.object(takeover, "is_serving", return_value=True).start()
		patch.object(
			closure.frappe,
			"get_cached_doc",
			side_effect=lambda *args: veil if args[0] == "Webshop Settings" else read(*args),
		).start()
		found = closure.find()
		self.assertEqual((found.by, found.message), ("site_maintenance", WORDS))
		for method in OLD_SHOP:
			with self.subTest(method=method):
				self.assertRaisesRegex(frappe.SessionStopped, WORDS, call, VISITOR, method)

	def test_the_servers_own_reading_of_a_website_offline_sees_its_shop(self):
		"""Nora builds a site before it goes online: she reads its pages from the server itself (the theme's flag)."""
		use_shop(self, website_online=0)
		frappe.local.flags.server_side_render = True
		self.addCleanup(frappe.local.flags.pop, "server_side_render", None)
		self.assertEqual(get_page_of_the_shop(VISITOR, "/products").status_code, 200)


class TestEveryShopClosedAtOnce(ClosedShopCase):
	def setUp(self):
		super().setUp()
		set_gate(custom_maintenance=1, custom_maintenance_message=WORDS)

	def test_nothing_is_sold_by_any_door(self):
		self.assert_closed(WORDS)

	def test_the_website_the_account_and_what_was_sent_stay_open(self):
		for user in OUTSIDE:
			for path in OPEN_PAGES:
				with self.subTest(user=user, path=path):
					answer = get_page_of_the_shop(user, path)
					self.assertNotEqual(answer.status_code, 503)
					self.assertNotIn(self.route, answer.get_data(as_text=True))
			for method in STILL_ANSWERED:
				with self.subTest(user=user, method=method):
					call(user, method)

	def test_the_old_shop_beside_ours_sells_nothing_either(self):
		for taken_over in (True, False):
			with patch.object(takeover, "is_serving", return_value=not taken_over):
				if not taken_over:
					self.close_the_old_shop()
				for user in OUTSIDE:
					for method in OLD_SHOP:
						with self.subTest(user=user, method=method, taken_over=taken_over):
							self.assertRaises(frappe.SessionStopped, call, user, method)

	def close_the_old_shop(self) -> None:
		from commera.api.admin import closure

		frappe.set_user(MERCHANT)
		closure.close_shop(message=WORDS)

	def test_the_home_keeps_its_page_without_the_products(self):
		for user, shown in ((VISITOR, False), (STAFF, True)):
			frappe.set_user(user)
			with (
				self.subTest(user=user),
				patch.object(sections.commera.sdk.catalog, "get_product_cards_for", return_value=["card"]),
			):
				settings = frappe._dict(source="hand_picked", products=[self.variant.name])
				self.assertEqual(bool(sections.get_section_products(settings, 4)), shown)
		frappe.set_user(VISITOR)
		context = frappe._dict()
		listing.populate_listing_context(context, base_path="/", allow_search=False, allow_collection=False)
		self.assertEqual(context, {}, "the section « product list » is drawn only when the page has a list")

	def test_the_menu_of_the_account_names_no_page_that_is_closed(self):
		frappe.set_user(CUSTOMER)
		routes = [entry.route for entry in account_menu.get_account_menu()]
		self.assertIn("/account/orders", routes)
		self.assertNotIn("/account/wishlist", routes)
		self.assertNotIn("/quick-order", routes)


class TestTheMerchantClosesAndOpens(ClosedShopCase):
	"""One shop or all of them, the words, the hour: closed and opened by the shop's admin alone."""

	BESIDE = "ZZ Shop Beside"

	def setUp(self):
		super().setUp()
		from commera.api.admin import closure, shops

		self.closure = closure
		self.make_shop()
		shops.create_shop(self.BESIDE, "zz-beside.example.test")
		for name in (TITLE, self.BESIDE):
			frappe.db.set_value(PROFILE, name, "website_online", 1)
		# A rule of the whole store needs a main shop, the one that answers where no other does.
		if not frappe.db.exists(PROFILE, {"is_default": 1}):
			frappe.db.set_value(PROFILE, self.BESIDE, "is_default", 1)

	def enter(self, name: str) -> None:
		"""The request of the shop `name`, with what the theme's map of the profiles holds of it, and none of our fields."""
		use_shop(self, name, website_online=1, maintenance_mode=0)

	def is_closed(self, name: str, user: str = VISITOR) -> bool:
		self.enter(name)
		return get_page_of_the_shop(user, "/products").status_code == 503

	def test_one_shop_closes_and_the_other_goes_on(self):
		frappe.set_user(MERCHANT)
		said = self.closure.close_shop(TITLE, f"<b>{WORDS}</b>")
		self.assertEqual((said["closed"]["by"], said["closed"]["message"]), ("shop", WORDS))
		self.enter(TITLE)
		self.assert_closed(WORDS)
		self.enter(self.BESIDE)
		self.assert_open()
		frappe.set_user(MERCHANT)
		self.assertIsNone(self.closure.open_shop(TITLE)["closed"])
		self.enter(TITLE)
		self.assert_open()

	def test_all_the_shops_close_and_one_of_them_opens_again(self):
		frappe.set_user(MERCHANT)
		self.closure.close_shop(message=WORDS)
		self.assertTrue(self.is_closed(TITLE) and self.is_closed(self.BESIDE))
		frappe.set_user(MERCHANT)
		self.closure.open_shop(TITLE)
		self.assertFalse(self.is_closed(TITLE))
		self.assertTrue(self.is_closed(self.BESIDE))
		self.enter(self.BESIDE)
		self.assertIn(WORDS, get_page_of_the_shop(VISITOR, "/products").get_data(as_text=True))
		frappe.set_user(MERCHANT)
		self.closure.open_shop()
		self.assertFalse(self.is_closed(self.BESIDE))

	def test_a_shop_opens_by_itself_at_the_hour_said(self):
		hour = get_datetime(add_to_date(now_datetime(), hours=2)).replace(microsecond=0)
		for name in (TITLE, None):
			with self.subTest(shop=name):
				frappe.set_user(MERCHANT)
				self.closure.close_shop(name, WORDS, str(hour))
				self.assertTrue(self.is_closed(TITLE))
				with patch("commera.closure.now_datetime", return_value=add_to_date(hour, seconds=1)):
					# The visitor does not wait for the record.
					self.assertFalse(self.is_closed(TITLE))
					closure.open_due_shops()
				self.assertFalse(self.is_closed(TITLE))
				frappe.set_user(MERCHANT)
				self.assertIsNone(self.closure.get_closure(TITLE)["closed"])

	def test_the_visitor_reads_the_hour_in_their_words(self):
		frappe.set_user(MERCHANT)
		self.closure.close_shop(TITLE, WORDS, "2040-01-02 08:00:00")
		profile = frappe.get_doc(PROFILE, TITLE).as_dict()
		for lang, said in (("fr", "2 janvier 2040, 08:00"), ("de", "2. Januar 2040, 08:00")):
			with (
				self.subTest(lang=lang),
				patch.object(frappe.local, "lang", lang),
				patch("commera.shop.get_profile", return_value=profile),
			):
				self.assertEqual(closure.get_words()["ends"], said)

	def test_an_hour_already_past_or_unreadable_closes_nothing(self):
		frappe.set_user(MERCHANT)
		for hour in ("2001-01-01 08:00:00", "not a date"):
			with self.subTest(hour=hour):
				self.assertRaises(frappe.ValidationError, self.closure.close_shop, TITLE, WORDS, hour)
		self.assertIsNone(self.closure.get_closure(TITLE)["closed"])

	def test_the_words_change_without_opening_the_shop(self):
		frappe.set_user(MERCHANT)
		self.closure.close_shop(TITLE, WORDS)
		said = self.closure.close_shop(TITLE, "Back on Monday.")["closed"]
		self.assertEqual((said["message"], said["ends"]), ("Back on Monday.", None))

	def test_nobody_but_who_runs_the_shop_closes_or_opens_it(self):
		for user in (CLERK, CUSTOMER, VISITOR):
			frappe.set_user(user)
			for act in (self.closure.close_shop, self.closure.open_shop):
				with self.subTest(user=user, act=act.__name__):
					self.assertRaises(frappe.PermissionError, act, TITLE)
		frappe.set_user(CLERK)
		self.assertFalse(self.closure.get_closure(TITLE)["can_change"])
		self.assertFalse(self.is_closed(TITLE))

	def test_a_shop_whose_website_is_offline_is_said_closed_by_it(self):
		frappe.db.set_value(PROFILE, TITLE, "website_online", 0)
		frappe.set_user(MERCHANT)
		self.assertEqual(self.closure.get_closure(TITLE)["closed"]["by"], "site_offline")
		self.assertIsNone(self.closure.get_closure(TITLE)["switch"], "its merchant closed nothing")
		said = self.closure.close_shop(TITLE, WORDS)
		self.assertEqual((said["closed"]["by"], said["switch"]["message"]), ("site_offline", WORDS))

	def test_the_home_says_what_the_visitors_meet_when_the_main_profile_answers_nobody(self):
		frappe.db.set_value(PROFILE, {"is_default": 1}, "enabled", 0)
		frappe.set_user(MERCHANT)
		with patch("commera.shop.get_profile", return_value=None):
			said = self.closure.get_closure()
		self.assertEqual((said["shop"], said["closed"]), (None, None))

	def test_before_the_takeover_the_same_button_closes_the_old_shop(self):
		with patch.object(takeover, "is_serving", return_value=True):
			frappe.set_user(MERCHANT)
			self.closure.close_shop(message=WORDS)
			self.assertEqual(frappe.db.get_single_value("Webshop Settings", "maintenance_webshop"), 1)
			self.assertEqual(self.closure.get_closure()["closed"]["message"], WORDS)
			self.closure.open_shop()
			self.assertIsNone(self.closure.get_closure()["closed"])
		self.assertFalse(frappe.db.get_single_value("Commera Settings", "custom_maintenance"))


class TestAWebsiteOfflineWhoseFormerShopSells(ShopScreenCase):
	"""This shop would open closed on it: its merchant answers for it before the takeover."""

	def setUp(self):
		super().setUp()
		from commera.api.admin import closure as screen

		self.screen = screen
		for target, name, value in (
			(takeover, "is_serving", True),
			(takeover, "read_awaited", True),
			(takeover, "start", None),
			(migration.preflight, "is_webshop_installed", True),
		):
			self.enterContext(patch.object(target, name, return_value=value))
		self.make_shop()
		for name in frappe.get_all(PROFILE, pluck="name"):
			frappe.db.set_value(PROFILE, name, {"enabled": 1, "website_online": int(name != TITLE)})
		frappe.set_user(MERCHANT)

	def get_named(self) -> list:
		return [row["name"] for row in takeover.get_state()["sold_offline"]]

	def test_the_takeover_names_it_and_does_not_start(self):
		self.assertEqual(self.get_named(), [TITLE])
		for start in (takeover_api.start_takeover, migration.check_ready):
			self.assertRaisesRegex(frappe.ValidationError, TITLE, start)
		self.assertIn(TITLE, preflight.render_report(preflight.get_preflight_report()))

	def test_online_or_closed_the_takeover_starts(self):
		for answer in (
			lambda: frappe.db.set_value(PROFILE, TITLE, "website_online", 1),
			lambda: self.screen.close_shop(TITLE),
			self.screen.close_shop,
			lambda: frappe.db.set_value(PROFILE, TITLE, "enabled", 0),
		):
			frappe.db.savepoint("asked")
			answer()
			self.assertEqual(self.get_named(), [])
			takeover_api.start_takeover()
			frappe.db.rollback(save_point="asked")
			for doctype, name in ((PROFILE, TITLE), ("Webshop Settings", "Webshop Settings")):
				frappe.clear_document_cache(doctype, name)

	def test_a_website_that_only_presents_is_not_named(self):
		if not frappe.get_meta(PROFILE).has_field("site_kind"):
			self.skipTest("the theme is not installed here")
		frappe.db.set_value(PROFILE, TITLE, {"site_kind": "Showcase", "is_default": 0})
		self.assertEqual(self.get_named(), [])

	def test_nothing_is_asked_once_the_shop_is_taken_over(self):
		with patch.object(takeover, "is_serving", return_value=False):
			self.assertEqual(self.get_named(), [])


class TestAClosedShopAnswersAPartnerSo(IntegrationTestCase):
	"""The partner API is a third door on the same products and the same orders."""

	def ask(self, method: str, address: str) -> tuple:
		door = PartnerApiRenderer(f"partner/v1/{address}")
		access = frappe._dict(shop=None, scope_catalogue=1, scope_orders=1, scope_send_orders=1)
		answered = {key: lambda *args: {"answered": 1} for key in ("GET", "POST")}
		routes = {
			key: (label, scope, dict.fromkeys(handlers, answered["GET"]))
			for key, (label, scope, handlers) in ROUTES.items()
		}
		with (
			patch.dict(renderer.ROUTES, routes),
			patch.object(renderer.partner_access, "enabled", return_value=True),
			patch.object(renderer.partner_access, "authenticate", return_value=access),
			patch.object(renderer.partner_access, "check_quota"),
			patch.object(renderer.partner_access, "record_use"),
			patch.object(renderer.orders, "check_owner"),
			patch.object(renderer.journal, "record"),
		):
			set_request(method=method, path=f"/partner/v1/{address}")
			answer = door.render()
		return answer.status_code, answer.get_data(as_text=True)

	def test_no_product_is_shown_while_the_orders_sent_are_read(self):
		"""A new order is refused where it is made: test_partner_orders.TestTheSameKey."""
		self.addCleanup(set_gate, custom_maintenance=0)
		for closed, refused in ((0, 200), (1, 503)):
			set_gate(custom_maintenance=closed)
			for method, address, status in (
				("GET", "products", refused),
				("GET", "products/A-1", refused),
				("GET", "orders", 200),
				("GET", "orders/SAL-1", 200),
				("GET", "addresses", 200),
			):
				with self.subTest(closed=closed, method=method, address=address):
					answered, body = self.ask(method, address)
					self.assertEqual(answered, status)
					self.assertEqual("shop_closed" in body, status == 503)

	def test_the_old_shops_own_engine_takes_no_order_either(self):
		"""It answers a partner until the merchant ticks this one: closed, the refusal comes from here."""
		self.addCleanup(set_gate, custom_maintenance=0)
		with patch.object(renderer.partner_access, "enabled", return_value=False):
			for closed in (0, 1):
				set_gate(custom_maintenance=closed)
				for method, address, refused in (
					("POST", "orders", True),
					("GET", "products", True),
					("GET", "orders", False),
					("GET", "", False),
				):
					with self.subTest(closed=closed, method=method, address=address):
						door = PartnerApiRenderer(f"partner/v1/{address}")
						set_request(method=method, path=f"/partner/v1/{address}")
						self.assertEqual(door.can_render(), bool(closed and refused))
						if door.can_render():
							self.assertIn("shop_closed", door.render().get_data(as_text=True))


# Of the team: each asks for a role or a right no customer has, played in TestTheTeamsCallsRefuseACustomer.
OF_THE_TEAM = (
	"admin.analytics_cards.addtocart_count",
	"admin.analytics_cards.ga4_activeusers_count",
	"admin.analytics_cards.ga4_addtocart_count",
	"admin.analytics_cards.ga4_begincheckout_count",
	"admin.analytics_cards.ga4_pageview_count",
	"admin.analytics_cards.ga4_purchase_count",
	"admin.analytics_cards.ga4_sessions_count",
	"admin.analytics_cards.ga4_viewitem_count",
	"admin.analytics_cards.get_facebook_summary",
	"admin.analytics_cards.get_ga4_summary",
	"admin.analytics_cards.initiatecheckout_count",
	"admin.analytics_cards.pageview_count",
	"admin.analytics_cards.purchase_count",
	"admin.analytics_cards.viewcontent_count",
	"admin.analytics_dashboard.get_abandoned_carts",
	"admin.analytics_dashboard.get_device_split",
	"admin.analytics_dashboard.get_external_summaries",
	"admin.analytics_dashboard.get_funnel",
	"admin.analytics_dashboard.get_item_analytics",
	"admin.analytics_dashboard.get_landing_pages",
	"admin.analytics_dashboard.get_live_view",
	"admin.analytics_dashboard.get_overview",
	"admin.analytics_dashboard.get_product_engagement",
	"admin.analytics_dashboard.get_sales_heatmap",
	"admin.analytics_dashboard.get_sales_timeseries",
	"admin.analytics_dashboard.get_stock_movement",
	"admin.analytics_dashboard.get_top_products",
	"admin.analytics_dashboard.get_tracking_health",
	"admin.analytics_dashboard.get_traffic_sources",
	"admin.refunds.create_order_refund",
	"admin.desk_forms.get_form_settings",
	"admin.variant_pricing.set_variant_prices",
)


class TestEveryCallOfACustomerHasItsPlace(IntegrationTestCase):
	"""Every call of `commera.api` for signed-in people alone buys (API_CLASSES), shuts with the shop (CUSTOMER_METHODS),
	or is named here with why it answers while the shop is closed and its prices hidden. A new one in none of the three fails."""

	API = "commera.api."
	# The dashboard's own calls, too many to name: its team's alone.
	DASHBOARD = "commera.api.admin."
	STAYS_OPEN: ClassVar = {
		"their own account and papers: the amounts were agreed with them, on orders, invoices and quotes that exist": (
			"storefront.account.delete_address",
			"storefront.account.get_profile",
			"storefront.account.list_addresses",
			"storefront.account.list_orders",
			"storefront.account.save_address",
			"storefront.account.update_profile",
			"storefront.gift_cards.list_my_gift_cards",  # upstream's card: always empty here
			"storefront.invoices.get",
			"storefront.invoices.get_payment",
			"storefront.invoices.open_fields",
			"storefront.invoices.start_payment",
			"storefront.orders.cancel_order",
			"storefront.orders.cancel_return_request",
			"storefront.orders.download_order_xlsx",
			"storefront.orders.get_invoice_url",
			"storefront.orders.get_return_options",
			"storefront.orders.request_return",
			"storefront.papers.download_delivery_note",
			"storefront.papers.download_invoice",
			"storefront.partner_api.create_partner_key",
			"storefront.partner_api.delete_partner_key",
			"storefront.partner_api.get_partner_access",
			"storefront.partner_api.request_partner_access",
			"storefront.reviews.submit_review",
			"storefront.reviews.update_review",
			"storefront.wholesale.apply_for_b2b",
			"storefront.wholesale.get_buyer_quote",
			"storefront.wholesale.get_buyer_quotes",
		),
		"a reseller's catalogues, already made: the merchant opened these prices to that customer himself": (
			"storefront.reseller_catalogues.change_catalogue_feed_address",
			"storefront.reseller_catalogues.clean_catalogue_logo",
			"storefront.reseller_catalogues.close_catalogue_link",
			"storefront.reseller_catalogues.delete_catalogue",
			"storefront.reseller_catalogues.delete_catalogue_feed",
			"storefront.reseller_catalogues.get_catalogue_feeds",
			"storefront.reseller_catalogues.get_catalogue_link",
			"storefront.reseller_catalogues.get_catalogues",
			"storefront.reseller_catalogues.open_catalogue_link",
			"storefront.reseller_catalogues.preview_catalogue_brand",
			"storefront.reseller_catalogues.refresh_catalogue_feed",
			"storefront.reseller_catalogues.save_catalogue_brand",
			"storefront.reseller_catalogues.save_catalogue_margins",
			"storefront.reseller_catalogues.send_catalogue",
		),
		"it takes a product off their list, and answers with that list, its prices only where the shop shows them": (
			"storefront.wishlist.remove_from_wishlist",
		),
	}

	def test_each_has_one_place_and_none_is_stale(self):
		found = find_customer_methods()
		self.assertEqual(sorted(set(closure.CUSTOMER_METHODS) - found), [])
		placed = [
			*(name for name in guest_gates.METHOD_CLASS if name in found),
			*closure.CUSTOMER_METHODS,
			*(f"{self.API}{name}" for names in self.STAYS_OPEN.values() for name in names),
		]
		self.assertEqual(sorted(name for name in set(placed) if placed.count(name) > 1), [])
		asked = {name for name in found if name.startswith(self.API) and not name.startswith(self.DASHBOARD)}
		self.assertEqual(sorted(asked - set(placed)), [], "a call with no place: say here why it may answer")
		self.assertEqual(sorted({name for name in placed if name.startswith(self.API)} - asked), [])

	def test_the_doors_of_the_old_shop_are_named_as_it_names_them(self):
		if "webshop" not in frappe.get_installed_apps():
			self.skipTest("the old shop is not on this site")
		for name in closure.OLD_SHOP_METHODS:
			with self.subTest(name=name):
				self.assertIn(frappe.get_attr(name), frappe.whitelisted)


class TestTheTeamsCallsRefuseACustomer(GateCase):
	def test_each_one_does_on_records_that_exist(self):
		values = {
			"doctype": "Item",
			"from_date": "2026-01-01",
			"to_date": "2026-01-31",
			"item_code": self.size_item_codes[0],
			"item_codes": self.size_item_codes[:1],
			"item_template": frappe.db.get_value("Item", self.size_item_codes[0], "variant_of"),
			"order_id": make_test_sales_order().name,
		}
		frappe.set_user(CUSTOMER)
		for name in (*OF_THE_TEAM, "admin.desk_forms.get_stock_for_items"):
			method = frappe.get_attr(f"commera.api.{name}")
			asked = {
				key: values[key]
				for key, parameter in inspect.signature(method).parameters.items()
				if parameter.default is parameter.empty
			}
			with self.subTest(name=name):
				self.assertRaises(frappe.PermissionError, method, **asked)


class TestAPaymentBegunBeforeTheClosing(IntegrationTestCase):
	"""The buyer is at the bank's when the shop closes: their order is born. One who only chose to pay later orders."""

	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	create_pending_payment_request = hooks.TestPaymentHookIdempotency.create_pending_payment_request
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders
	ENDINGS = (f"{API}checkout.complete", "commera.api.storefront.browser_checkout.confirm_payment")

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_mode_of_payment()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		hooks.remove_stripe_gateway()
		frappe.db.commit()

	def setUp(self):
		hooks.StubStripeClient.reset()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		before = frappe.db.get_single_value("Commera Settings", "sale_price_list")
		self.addCleanup(hooks.set_sale_price_list, before)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()
		self.shopper = self.create_shopper_user(self.contact_email)

	def close(self) -> None:
		frappe.set_user("Administrator")
		set_gate(custom_maintenance=1, custom_maintenance_message=WORDS)
		self.addCleanup(set_gate, custom_maintenance=0, custom_maintenance_message="")

	def test_the_order_is_born_and_its_buyer_reads_it(self):
		request = self.create_pending_payment_request(self.quotation)
		self.close()
		for method in self.ENDINGS:
			for reference in (request.name, request.order_ref, self.quotation.name):
				with self.subTest(method=method, reference=reference):
					call(self.shopper, method, reference_id=reference)
					said = frappe.get_attr(method)(reference)
					self.assertEqual(said["status"], "Paid")
		self.assertEqual(len(self.submitted_sales_orders()), 1)

	def test_the_provider_tells_the_payment_while_the_buyer_is_away(self):
		request = self.create_pending_payment_request(self.quotation)
		self.close()
		call(VISITOR, "commera.commera_payment_gateways.api.handle_webhook")
		frappe.set_user("Administrator")
		request.reload()
		request.sync_status()
		self.assertEqual(len(self.submitted_sales_orders()), 1)

	def test_a_cart_nobody_paid_is_ordered_by_no_address(self):
		self.close()
		for method in self.ENDINGS:
			for values in ({}, {"reference_id": self.quotation.name}, {"reference_id": "nothing"}):
				with self.subTest(method=method, values=values):
					self.assertRaisesRegex(
						frappe.SessionStopped, WORDS, call, self.shopper, method, payment_mode="COD", **values
					)

	def test_a_buyer_who_ordered_too_late_is_told_so(self):
		"""Not by a 503: the page a payment comes back to would ask again for a minute, then speak of the connection."""
		self.close()
		for method in self.ENDINGS:
			with self.subTest(method=method), self.assertRaises(frappe.SessionStopped) as refusal:
				call(self.shopper, method, reference_id=self.quotation.name)
			self.assertEqual(refusal.exception.http_status_code, 409)
			self.assertIn("Your order was not placed.", str(refusal.exception))

	def test_the_cart_of_a_closed_shop_is_not_ordered_at_the_address_of_another(self):
		if not frappe.get_meta("Quotation").has_field(shop.STAMP_FIELD):
			self.skipTest("a cart says its shop with the theme's field")
		beside = frappe._dict(name="ZZ Beside", custom_shop_closed=1, custom_shop_closed_message=WORDS)
		read = frappe.get_cached_doc
		frappe.db.set_value("Quotation", self.quotation.name, shop.STAMP_FIELD, beside.name)
		with (
			patch.object(shop, "has_profiles", return_value=True),
			patch.object(
				guest_gates.frappe,
				"get_cached_doc",
				side_effect=lambda *args: beside if args[-1] == beside.name else read(*args),
			),
		):
			for method in self.ENDINGS:
				with self.subTest(method=method):
					self.assertRaises(
						guest_gates.OrderedTooLate,
						call,
						self.shopper,
						method,
						reference_id=self.quotation.name,
					)
			beside.custom_shop_closed = 0
			call(self.shopper, self.ENDINGS[0], reference_id=self.quotation.name)

	def stop_selling(self, reason: str = "") -> None:
		"""How a merchant stops taking orders without closing: products to look at, quotes, or no price. "" sells again."""
		frappe.set_user("Administrator")
		frappe.db.set_default(guest_gates.PURCHASE_OFF, int(reason == "catalogue"))
		set_gate(
			custom_quote_mode=int(reason == "quote"),
			custom_prices_shown=guest_gates.PRICES_NOBODY
			if reason == "prices"
			else guest_gates.PRICES_EVERYONE,
		)

	def pay_then(self, stop, **values) -> tuple[str, str]:
		"""(the payment of a cart, a cart nobody paid), both from before the shop stopped selling."""
		self.stop_selling()
		paid, unpaid = self.create_cart_quotation(), self.create_cart_quotation()
		for cart in (paid, unpaid):
			cart.db_set(values)
		request = self.create_pending_payment_request(paid)
		stop()
		return request, unpaid.name

	def assert_ends_in_one_order(self, user: str, method: str, request) -> None:
		for reference in (request.name, request.ref_docname):  # come back, then read again
			call(user, method, reference_id=reference)
			self.assertEqual(frappe.get_attr(method)(reference)["status"], "Paid")
		placed = frappe.get_all(
			"Sales Order Item", {"prevdoc_docname": request.ref_docname, "docstatus": 1}, pluck="parent"
		)
		self.assertEqual(len(placed), 1)

	def test_a_shop_that_stops_selling_orders_what_was_paid_before(self):
		self.addCleanup(frappe.db.set_default, guest_gates.PURCHASE_OFF, None)
		self.addCleanup(self.stop_selling)
		for reason in ("catalogue", "quote", "prices"):
			for method in self.ENDINGS:
				with self.subTest(reason=reason, method=method):
					request, unpaid = self.pay_then(lambda reason=reason: self.stop_selling(reason))
					self.assert_ends_in_one_order(self.shopper, method, request)
					for refused, values in (
						(f"{API}checkout.start_payment", {}),
						(method, {}),
						(method, {"reference_id": unpaid, "payment_mode": "COD"}),
					):
						self.assertRaises(frappe.PermissionError, call, self.shopper, refused, **values)

	def test_and_what_a_visitor_paid_before(self):
		"""Of a shop now for businesses, or that shows its prices to its customers alone."""
		self.addCleanup(self.stop_selling)
		key = frappe.generate_hash(length=16)
		browser = patch("commera.checkout.guest.get_guest_cart_key", return_value=key)
		for businesses, prices in (
			(True, guest_gates.PRICES_EVERYONE),
			(False, guest_gates.PRICES_SIGNED_IN),
		):
			for method in self.ENDINGS:
				reserved = patch.object(shop, "is_business_only", return_value=businesses)
				with self.subTest(businesses=businesses, method=method), reserved:
					request, unpaid = self.pay_then(
						lambda prices=prices: set_gate(custom_prices_shown=prices), custom_guest_cart_key=key
					)
					call(VISITOR, method, reference_id=request.name)
					with self.assertRaises(frappe.PermissionError):
						frappe.get_attr(method)(request.name)  # another browser
					with browser:
						self.assert_ends_in_one_order(VISITOR, method, request)
						self.assertRaises(frappe.PermissionError, call, VISITOR, method, reference_id=unpaid)

	def test_a_quote_sent_before_is_still_paid(self):
		frappe.db.set_value("Quotation", self.quotation.name, "commera_is_b2b_quote", 1)
		self.close()
		for method in self.ENDINGS:
			with self.subTest(method=method):
				call(self.shopper, method, reference_id=self.quotation.name)
