# //// Neoffice — added file (no upstream equivalent)
"""Several shops on one ERP, one per Website Profile (shop.py): each domain keeps its own home and cache, a shop for
businesses takes no order and no signup from a visitor, and a frozen or indebted customer cannot order."""

from unittest.mock import patch

import frappe
from frappe.utils import set_request

from commera import hooks as commera_hooks
from commera import shop
from commera.checkout.payments import open_checkout, resolve_checkout_payment
from commera.commera_b2b import offline
from commera.customers.sign_in import SIGNUP, create_shopper_user, enqueue_shopper_otp
from commera.localization import routing
from commera.setup.onboarding import get_default_company
from commera.storefront import cache as storefront_cache
from commera.tests import test_offline_payments as offline_tests
from commera.tests import test_payment_hooks as hooks
from commera.tests.guest_gate_support import CUSTOMER, STAFF, VISITOR, set_gate
from commera.tests.shop_support import TRADE_SHOP, leave_shop, open_on_the_shop, use_shop
from commera.tests.test_guest_gates import PageCase, call_api
from commera.tests.test_localization import use_storefront_languages

ADD_LINES = "commera.api.storefront.cart.add_lines"
GET_PRODUCTS = "commera.api.storefront.products.get_products"
NEW_SHOPPER = "zz-trade-newcomer@example.com"


class TestAShopForBusinesses(PageCase):
	ADD_TO_CART = "add_to_cart()"

	def test_a_visitor_cannot_fill_its_cart_and_a_customer_can(self):
		use_shop(self, b2b_only=1)
		with self.assertRaises(frappe.PermissionError):
			call_api(VISITOR, ADD_LINES)
		call_api(CUSTOMER, ADD_LINES)

	def test_the_main_shop_still_takes_a_visitor_s_cart(self):
		use_shop(self, b2b_only=0, is_default=1)
		call_api(VISITOR, ADD_LINES)

	def test_its_catalogue_stays_open_to_a_visitor(self):
		use_shop(self, b2b_only=1)
		call_api(VISITOR, GET_PRODUCTS)

	def test_its_cart_page_asks_a_visitor_to_sign_in(self):
		use_shop(self, b2b_only=1)
		for path in ("/cart", "/cart/checkout"):
			with self.subTest(path=path):
				self.assertEqual(self.get_status(VISITOR, path), 403)
		self.assertNotEqual(self.get_status(CUSTOMER, "/cart"), 403)

	def test_its_product_page_offers_a_visitor_to_sign_in_instead_of_buying(self):
		use_shop(self, b2b_only=1)
		for user, buys in ((VISITOR, False), (CUSTOMER, True)):
			with self.subTest(user=user):
				frappe.set_user(user)
				set_request(method="GET", path=f"/products/{self.route}")
				from frappe.website.serve import get_response

				body = get_response().get_data(as_text=True)
				self.assertEqual(self.ADD_TO_CART in body, buys)
				self.assertEqual("Sign in to order" in body, not buys)

	def test_a_visitor_cannot_sign_himself_up(self):
		use_shop(self, b2b_only=1)
		frappe.set_user(VISITOR)
		with self.assertRaises(frappe.PermissionError):
			enqueue_shopper_otp(NEW_SHOPPER, signup=True, purpose=SIGNUP)
		with self.assertRaises(frappe.PermissionError):
			create_shopper_user(NEW_SHOPPER, "ZZ Newcomer")
		self.assertFalse(frappe.db.exists("User", NEW_SHOPPER))

	def test_the_main_shop_still_opens_an_account_for_a_visitor(self):
		use_shop(self, b2b_only=0, is_default=1)
		frappe.set_user(VISITOR)
		self.assertEqual(create_shopper_user(NEW_SHOPPER, "ZZ Newcomer"), NEW_SHOPPER)


class TestAnAppInstalledBeforeTheTheme(PageCase):
	"""An app's hooks run in the order the apps were installed. Where the theme came after Commera, ours met a request
	whose shop nobody had read yet: the page kept for a visitor of the first shop, with its prices, answered in the others."""

	MAIN, TRADE = "zz-main.example.com", "zz-trade.example.com"

	def setUp(self):
		super().setUp()
		shops = {
			self.MAIN: frappe._dict(name="ZZ Main", is_default=1, primary_domain=self.MAIN),
			self.TRADE: frappe._dict(name=TRADE_SHOP, primary_domain=self.TRADE),
		}

		def read_the_shop():
			frappe.local.website_profile_doc = shops[frappe.local.request.host]

		self.addCleanup(self.forget_the_request)
		conf = frappe.local.conf
		self.addCleanup(setattr, frappe.local, "conf", conf)
		# A site that is served, as a client's: without this Frappe adds the port of its development server to every link.
		self.conf = frappe._dict(conf, host_name=f"https://{self.MAIN}", restart_supervisor_on_update=1)
		flags = frappe.flags.get("enable_storefront_cache_in_test")
		self.addCleanup(setattr, frappe.flags, "enable_storefront_cache_in_test", flags)
		frappe.flags.enable_storefront_cache_in_test = True
		self.addCleanup(frappe.session.data.__setitem__, "csrf_token", frappe.session.data.get("csrf_token"))
		for target, name, options in (
			(shop, "get_address_reader", {"return_value": read_the_shop}),
			# The fixtures are not committed, and uncommitted writes keep the cache off by themselves.
			(storefront_cache, "is_domain_dirty", {"return_value": False}),
		):
			guard = patch.object(target, name, **options)
			guard.start()
			self.addCleanup(guard.stop)

	def visit(self, host: str) -> str | None:
		"""What our hooks alone answer to a visitor: the page kept for this address, or None when it is to be made."""
		leave_shop(self)
		self.forget_the_request()
		frappe.set_user(VISITOR)
		frappe.session.data["csrf_token"] = None
		frappe.local.conf = frappe._dict(self.conf)
		set_request(method="GET", path="/products", base_url=f"https://{host}")
		try:
			for hook in commera_hooks.before_request:
				frappe.get_attr(hook)()
		except storefront_cache.CachedStorefrontResponse as kept:
			return kept.get_response().get_data(as_text=True)
		return None

	def test_a_shop_never_answers_with_the_page_of_another(self):
		self.assertIsNone(self.visit(self.MAIN))
		storefront_cache.store_cached_ssr_response("products", "<p>100.00</p>")
		self.assertEqual(self.visit(self.MAIN), "<p>100.00</p>")
		self.assertIsNone(self.visit(self.TRADE))
		storefront_cache.store_cached_ssr_response("products", "<p>61.35</p>")
		self.assertEqual(self.visit(self.TRADE), "<p>61.35</p>")
		self.assertEqual(self.visit(self.MAIN), "<p>100.00</p>")

	def test_the_links_of_a_shop_carry_its_domain(self):
		self.visit(self.TRADE)
		self.assertEqual(frappe.utils.get_url("/products"), f"https://{self.TRADE}/products")

	def test_a_shop_for_businesses_closes_the_session_it_refuses(self):
		reserved = frappe._dict(name=TRADE_SHOP, primary_domain=self.TRADE, b2b_only=1)

		def read_the_shop():
			frappe.local.website_profile_doc = reserved

		leave_shop(self)
		frappe.set_user(CUSTOMER)
		set_request(method="GET", path="/products", base_url=f"https://{self.TRADE}")
		with (
			patch.object(shop, "get_address_reader", return_value=read_the_shop),
			patch.object(shop, "admits", side_effect=RuntimeError("asked")),
			self.assertRaisesRegex(RuntimeError, "asked"),
		):
			for hook in commera_hooks.before_request:
				frappe.get_attr(hook)()


class TestTheThemeReadsTheAddress(PageCase):
	def test_the_reader_is_there_on_a_site_that_has_the_theme(self):
		"""Its import is guarded, for an ERP without the theme: a new name over there would bring the other shop's pages
		back without a word."""
		has_theme = "neoffice_theme" in frappe.get_installed_apps()
		self.assertEqual(callable(shop.get_address_reader()), has_theme)

	def test_without_the_theme_nobody_reads_it_and_the_page_is_served(self):
		with patch.object(frappe, "get_installed_apps", return_value=["frappe", "erpnext", "commera"]):
			self.assertIsNone(shop.get_address_reader())
			shop.read_the_address()


class TestEachShopItsOwnPages(PageCase):
	def test_a_shop_speaks_the_language_of_its_site_unless_the_address_names_one(self):
		use_storefront_languages(self, "en", published=("en", "fr", "de"))
		self.addCleanup(self.forget_the_request)
		for own, path, spoken in (
			(None, "/products", "en"),
			("fr", "/products", "fr"),
			("fr", "/de/products", "de"),
			("fr", "/", "fr"),
		):
			with self.subTest(own=own, path=path):
				self.forget_the_request()
				use_shop(self, language=own)
				frappe.set_user(VISITOR)
				set_request(method="GET", path=path)
				routing.localize_request()
				self.assertEqual(frappe.local.lang, spoken)

	def test_a_shop_with_a_home_page_of_its_own_keeps_it(self):
		self.addCleanup(setattr, frappe.local.flags, "home_page", frappe.local.flags.home_page)
		open_on_the_shop(self)
		for home, expected in (("zz-trade-home", "zz-trade-home"), (None, "index")):
			with self.subTest(home=home):
				use_shop(self, home_route=home)
				frappe.local.flags.home_page = home
				frappe.set_user(VISITOR)
				set_request(method="GET", path="/")
				routing.localize_request()
				self.assertEqual(frappe.local.flags.home_page, expected)

	def test_two_shops_never_share_a_cached_answer(self):
		set_request(method="GET", path="/products")
		frappe.set_user(VISITOR)
		keys = {}
		for name, fields in (("ZZ Shop A", {}), ("ZZ Shop B", {}), ("ZZ Main", {"is_default": 1})):
			use_shop(self, name, **fields)
			keys[name] = (storefront_cache._locale_context(), storefront_cache._ssr_cache_key("products"))
		leave_shop(self)
		no_profile = (storefront_cache._locale_context(), storefront_cache._ssr_cache_key("products"))
		self.assertNotEqual(keys["ZZ Shop A"], keys["ZZ Shop B"])
		self.assertNotEqual(keys["ZZ Shop A"], no_profile)
		# The main site keys as an ERP with one shop does: nothing changes for it.
		self.assertEqual(keys["ZZ Main"], no_profile)

	def test_a_closed_shop_serves_no_cached_page(self):
		self.addCleanup(
			setattr,
			frappe.flags,
			"enable_storefront_cache_in_test",
			frappe.flags.get("enable_storefront_cache_in_test"),
		)
		frappe.flags.enable_storefront_cache_in_test = True
		frappe.set_user(VISITOR)
		self.addCleanup(frappe.session.data.__setitem__, "csrf_token", frappe.session.data.get("csrf_token"))
		frappe.session.data["csrf_token"] = None
		# The fixtures are not committed, and uncommitted writes keep the cache off by themselves.
		clean = patch.object(storefront_cache, "is_domain_dirty", return_value=False)
		clean.start()
		self.addCleanup(clean.stop)
		set_request(method="GET", path="/products")
		self.assertTrue(storefront_cache.is_cacheable_ssr_request("products"))
		use_shop(self, maintenance_mode=1)
		self.assertFalse(storefront_cache.is_cacheable_ssr_request("products"))
		use_shop(self, website_online=0)
		for page in ("", "products"):
			self.assertFalse(storefront_cache.is_cacheable_ssr_request(page), page)
		leave_shop(self)
		set_gate(custom_maintenance=1)
		self.assertFalse(storefront_cache.is_cacheable_ssr_request("products"))

	def test_the_shop_of_a_website_in_maintenance_refuses_the_calls_of_a_visitor_and_of_a_customer(self):
		use_shop(self, maintenance_mode=1, maintenance_message="Counting stock at the trade counter.")
		for user in (VISITOR, CUSTOMER):
			with self.subTest(user=user):
				with self.assertRaisesRegex(frappe.SessionStopped, "trade counter"):
					call_api(user, GET_PRODUCTS)
		call_api(STAFF, GET_PRODUCTS)


def use_the_site_company(case) -> None:
	"""A site without the demo company of the fixtures (a copy of a live ERP) sells with its own."""
	company = frappe.defaults.get_global_default("company") or frappe.db.get_value("Company", {}, "name")
	stand_ins = patch.multiple(
		hooks,
		COMPANY=company,
		CURRENCY=frappe.db.get_value("Company", company, "default_currency"),
		ITEM_GROUP=frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
		PRICE_LIST="ZZ Front Door Selling",
	)
	stand_ins.start()
	case.addClassCleanup(stand_ins.stop)


def choose_a_qr_mode() -> None:
	"""A site with several QR accounts (a copy of a live ERP) is told which one a transfer order asks to be paid."""
	if modes := offline.get_qr_modes(get_default_company()):
		settings = "Transfer Before Shipping Payment Settings"
		frappe.db.set_single_value(settings, "mode_of_payment", modes[0])


def allow_items_without_a_website_item(test) -> None:
	"""A site that still carries the old shop refuses a cart quotation of an item that shop does not publish."""
	if not frappe.db.exists("DocType", "Webshop Settings"):
		return
	settings, field = "Webshop Settings", "allow_non_website_items_in_cart_quotation"
	before = frappe.db.get_single_value(settings, field)
	test.addCleanup(frappe.clear_document_cache, settings, settings)
	test.addCleanup(frappe.db.set_single_value, settings, field, before)
	frappe.db.set_single_value(settings, field, 1)
	frappe.clear_document_cache(settings, settings)


class TestTheStandingOfTheBuyer(offline_tests.OfflineCase):
	"""The order is submitted with the shop's rights, which hold every role: the buyer's standing is asked first."""

	@classmethod
	def setUpClass(cls):
		if not frappe.db.exists("Company", hooks.COMPANY):
			use_the_site_company(cls)
		super().setUpClass()

	def setUp(self):
		choose_a_qr_mode()
		super().setUp()

	def create_cart_quotation(self):
		allow_items_without_a_website_item(self)
		return offline_tests.OfflineCase.create_cart_quotation(self, currency=hooks.CURRENCY)

	def accounts_setting(self, fieldname: str, value: str) -> None:
		before = frappe.db.get_single_value("Accounts Settings", fieldname)
		frappe.db.set_single_value("Accounts Settings", fieldname, value)
		self.addCleanup(frappe.db.set_single_value, "Accounts Settings", fieldname, before)

	def let_only_accounts_managers_order_for_a_frozen_customer(self) -> None:
		"""Frappe 15 keeps that role in Accounts Settings, Frappe 16 on the company."""
		if frappe.get_meta("Accounts Settings").has_field("frozen_accounts_modifier"):
			return self.accounts_setting("frozen_accounts_modifier", "Accounts Manager")
		field = "role_allowed_for_frozen_entries"
		before = frappe.db.get_value("Company", hooks.COMPANY, field)
		frappe.db.set_value("Company", hooks.COMPANY, field, "Accounts Manager")
		self.addCleanup(frappe.db.set_value, "Company", hooks.COMPANY, field, before)

	def assert_no_order(self, method: str) -> None:
		frappe.set_user(self.shopper)
		with self.assertRaises(frappe.ValidationError):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), method)
			resolve_checkout_payment(self.quotation.name, method)
		frappe.set_user("Administrator")
		self.assertEqual(self.submitted_sales_orders(self.quotation.name), [])

	def test_a_frozen_customer_cannot_order(self):
		self.let_only_accounts_managers_order_for_a_frozen_customer()
		frappe.db.set_value("Customer", self.customer, "is_frozen", 1)
		self.assert_no_order(offline_tests.TRANSFER)

	def test_an_order_on_account_past_the_credit_limit_is_refused(self):
		self.accounts_setting("credit_controller", "Accounts Manager")
		frappe.get_doc(
			{
				"doctype": "Customer Credit Limit",
				"parent": self.customer,
				"parenttype": "Customer",
				"parentfield": "credit_limits",
				"company": hooks.COMPANY,
				"credit_limit": 1,
			}
		).db_insert()
		frappe.clear_document_cache("Customer", self.customer)
		self.assert_no_order(offline_tests.ACCOUNT)

	def test_a_customer_within_his_limit_orders_on_account(self):
		_result, order = self.check_out(offline_tests.ACCOUNT)
		self.assertEqual(order.customer, self.customer)
