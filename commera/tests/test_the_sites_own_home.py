# //// Neoffice — added file (no upstream equivalent)
"""A website with a home page of its own keeps "/" beside the shop, wherever it named that page. One without
opens on the home of the shop's theme, as does one whose merchant chose it. Real requests, as three identities."""

from unittest import skipUnless
from unittest.mock import patch

import frappe
from frappe.app import run_after_request_hooks
from frappe.utils import set_request
from frappe.website.path_resolver import PathResolver
from frappe.website.utils import clear_cache
from werkzeug.exceptions import HTTPException

from commera import neo_storefront_access, shop
from commera.api.admin import home, shops
from commera.builder_themes.pages import is_builder_installed
from commera.localization.routing import localize_request
from commera.tests.guest_gate_support import IDENTITIES, VISITOR, set_gate
from commera.tests.shop_support import TRADE_SHOP, leave_shop, use_shop
from commera.tests.test_a_shops_own_rules import BESIDE, ShopRulesCase
from commera.tests.test_admin_shops import DOMAIN, PROFILE, TITLE, ensure_theme_stand_ins
from commera.tests.test_guest_gates import PageCase
from commera.tests.test_localization import use_storefront_languages
from commera.tests.test_the_welcome_before_the_takeover import BUYER, MERCHANT, WelcomeCase
from commera.webshop_catalog import takeover
from commera.webshop_catalog.fields import install_fields

ROUTE, WORDS = "zz-own-home", "ZZ the home of the website"
WEBSITE, SHOP = "website", "shop"
BUILDER_PAGE = "Builder Page"
# Where a page of the website is its home without anybody naming it.
DEFAULT_ROUTES = ("home", "index")


class HomeCase:
	"""A website with no page at its root, whatever the site the tests run on holds."""

	def leave_no_home(self) -> None:
		self.addCleanup(self.forget_the_pages)
		for doctype, title in self.get_page_types().items():
			frappe.db.set_value(doctype, {"route": ["in", DEFAULT_ROUTES]}, "published", 0)
			frappe.db.delete(doctype, {title: WORDS})
		if is_builder_installed():
			self.name_home("", "Builder Settings")
		self.name_home("")
		leave_shop(self)

	def get_page_types(self) -> dict[str, str]:
		"""What a page of the website is made of, and the field of its title."""
		return {"Web Page": "title"} | ({BUILDER_PAGE: "page_title"} if is_builder_installed() else {})

	def wait_for_the_takeover(self, waits: bool) -> None:
		"""Whether the former shop still serves its pages, whatever the site the tests run on waits for."""
		for asked in ("is_awaited", "is_serving"):
			self.enterContext(patch.object(takeover, asked, return_value=waits))

	def name_home(self, route: str, settings: str = "Website Settings") -> None:
		frappe.db.set_single_value(settings, "home_page", route)
		self.forget_the_pages()

	def forget_the_pages(self) -> None:
		"""What Frappe and Builder keep of the pages and of the home, which a test writes past them."""
		clear_cache()
		for settings in ("Website Settings", "Builder Settings"):
			frappe.clear_document_cache(settings, settings)
			frappe.db.value_cache.pop(settings, None)
		if is_builder_installed():
			from builder.builder.doctype.builder_page import builder_page

			builder_page.find_page_with_path.clear_cache()
			builder_page.get_web_pages_with_dynamic_routes.clear_cache()

	def make_page(self, doctype: str = "Web Page", route: str = ROUTE, **values) -> str:
		page = frappe.new_doc(doctype)
		if doctype == BUILDER_PAGE:
			page.update({"page_title": WORDS, "blocks": "[]"})
		else:
			page.update({"title": WORDS, "content_type": "HTML", "main_section_html": f"<p>{WORDS}</p>"})
		page.update({"route": route, "published": 1, **values})
		page.insert(ignore_permissions=True)
		# Builder writes an address of its own on a new page.
		page.db_set("route", route)
		self.forget_the_pages()
		return page.name

	def open(self, user: str, path: str = "/", **headers):
		"""Who answers a request made as the web server makes it, the shop or the website, and the answer."""
		if hasattr(frappe.local, "website_settings"):
			del frappe.local.website_settings
		frappe.local.flags.pop("home_page", None)
		frappe.local.request_cache.clear()
		frappe.set_user(user)
		set_request(method="GET", path=path, headers=headers)
		neo_storefront_access.install_site_search_guard()
		# Frappe reads what the hooks wrote of the home only outside tests.
		with patch.object(frappe, "in_test", False):
			try:
				localize_request()
			except HTTPException as answer:
				return SHOP, answer.get_response()
			_endpoint, page = PathResolver(frappe.local.request.path).resolve()
			response = page.render()
			run_after_request_hooks(frappe.local.request, response)
		return SHOP if type(page).__module__.startswith("commera.") else WEBSITE, response

	def assert_opens(self, answered_by: str, path: str = "/", users=IDENTITIES) -> None:
		for user in users:
			with self.subTest(user=user, path=path):
				who, response = self.open(user, path)
				self.assertEqual((who, response.status_code), (answered_by, 200))
				self.assertEqual(WORDS in response.get_data(as_text=True), answered_by == WEBSITE)


class TestTheRootOfAWebsite(HomeCase, PageCase):
	def setUp(self):
		super().setUp()
		self.wait_for_the_takeover(False)
		self.leave_no_home()

	def test_the_page_a_website_calls_its_home_keeps_the_root(self):
		for doctype in self.get_page_types():
			with self.subTest(doctype=doctype):
				name = self.make_page(doctype)
				self.name_home(ROUTE)
				self.assert_opens(WEBSITE)
				self.assert_opens(WEBSITE, f"/{ROUTE}")
				frappe.delete_doc(doctype, name, force=True, ignore_permissions=True)

	def test_so_does_one_with_a_website_profile_that_names_none(self):
		"""The theme makes the main profile without a home page: the website's settings keep naming it."""
		self.make_page()
		self.name_home(ROUTE)
		use_shop(self, is_default=1, home_page=None, home_route=None)
		self.assert_opens(WEBSITE)

	def test_an_address_of_the_page_that_leads_to_the_root_ends_on_it(self):
		"""The former shop sends /homepage, the route of many a site's own page, to the root."""
		self.make_page(route="homepage")
		self.name_home("homepage")
		who, response = self.open(VISITOR, "/homepage")
		if response.status_code in (301, 302):
			self.assertEqual(response.headers["Location"].rstrip("/"), "")
		else:
			self.assertEqual((who, response.status_code), (WEBSITE, 200))
		self.assert_opens(WEBSITE)

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_the_home_chosen_in_builder_is_one(self):
		self.make_page(BUILDER_PAGE)
		self.name_home(ROUTE, "Builder Settings")
		self.assert_opens(WEBSITE)

	def test_a_page_written_where_frappe_looks_for_the_home_is_one(self):
		for route in DEFAULT_ROUTES:
			with self.subTest(route=route):
				self.make_page(route=route)
				self.name_home(route)
				self.assert_opens(WEBSITE)
				self.leave_no_home()

	def test_without_a_home_of_its_own_the_root_is_the_shops(self):
		for named in ("", "index", "login", "me", "home", "products", "all-products", "zz-gone"):
			with self.subTest(named=named):
				self.name_home(named)
				self.assert_opens(SHOP)

	def test_a_page_taken_offline_gives_the_root_to_the_shop(self):
		name = self.make_page()
		self.name_home(ROUTE)
		self.assert_opens(WEBSITE, users=(VISITOR,))
		frappe.db.set_value("Web Page", name, "published", 0)
		self.forget_the_pages()
		self.assert_opens(SHOP)

	def test_the_home_of_the_theme_kept_for_a_visitor_never_hides_the_one_named_since(self):
		self.assert_opens(SHOP, users=(VISITOR, VISITOR))
		self.make_page()
		self.name_home(ROUTE)
		self.assert_opens(WEBSITE)

	def test_it_stays_open_beside_a_closed_shop(self):
		self.make_page()
		self.name_home(ROUTE)
		set_gate(custom_login_required=1)
		self.assert_opens(WEBSITE)
		self.assertEqual(self.open(VISITOR, "/products")[1].status_code, 403)

	def test_a_page_the_closed_shop_chose_itself_stays_closed(self):
		self.make_page()
		set_gate(custom_login_required=1)
		for is_default in (1, 0):
			with self.subTest(is_default=is_default):
				use_shop(self, home_page="zz", home_route=ROUTE, is_default=is_default)
				self.assertEqual(self.open(VISITOR)[1].status_code, 403)

	def test_a_home_whose_address_names_a_language_is_one(self):
		use_storefront_languages(self, "en", published=("en",), unpublished=("fr",))
		for route, answered_by in (("fr/zz-accueil", WEBSITE), ("fr/products", SHOP)):
			with self.subTest(route=route):
				self.make_page(route=route)
				self.name_home(route)
				self.assert_opens(answered_by)
				self.leave_no_home()

	def test_the_markdown_of_the_root_stays_the_shops(self):
		self.make_page()
		self.name_home(ROUTE)
		who, response = self.open(VISITOR, "/index.md")
		self.assertEqual((who, response.mimetype), (SHOP, "text/markdown"))

	def test_a_page_of_the_website_is_never_answered_nor_announced_as_the_shops_text(self):
		self.make_page()
		self.name_home(ROUTE)
		for accepted in ("text/html", "text/markdown"):
			with self.subTest(accepted=accepted):
				who, response = self.open(VISITOR, Accept=accepted)
				self.assertEqual((who, response.mimetype), (WEBSITE, "text/html"))
				self.assertNotIn("/index.md", str(response.headers))
		self.name_home("")
		self.assertIn("/index.md", str(self.open(VISITOR)[1].headers))

	def test_it_stays_while_the_former_shop_waits_to_be_taken_over(self):
		self.make_page()
		self.wait_for_the_takeover(True)
		self.assertEqual(self.open(VISITOR)[1].headers.get("Location"), "/all-products")
		self.name_home(ROUTE)
		self.assert_opens(WEBSITE)

	def test_a_page_kept_for_another_shop_is_no_home_of_this_one(self):
		if not is_builder_installed() or not frappe.db.has_column(BUILDER_PAGE, shops.PAGE_SHOP):
			self.skipTest("This site keeps no page for one shop")
		for route in (ROUTE, "index"):
			name = self.make_page(BUILDER_PAGE, route=route)
			self.name_home(route)
			for kept_for, main, beside in (
				(None, WEBSITE, SHOP),
				(TRADE_SHOP, WEBSITE, WEBSITE),
				("ZZ Another Shop", SHOP, SHOP),
			):
				frappe.db.set_value(BUILDER_PAGE, name, shops.PAGE_SHOP, kept_for)
				self.forget_the_pages()
				for is_default, answered_by in ((1, main), (0, beside)):
					with self.subTest(route=route, kept_for=kept_for, is_default=is_default):
						use_shop(self, is_default=is_default)
						self.assert_opens(answered_by)
			self.leave_no_home()

	def test_a_shop_beside_the_main_one_keeps_its_own_home(self):
		"""The website's home is the main shop's: a shop with an address of its own opened on its theme, and still does."""
		# A site with no default Website Profile (the CI's) has no main shop for this one to be beside.
		self.enterContext(patch.object(shop, "get_default_name", return_value="ZZ Main Shop"))
		for route in (ROUTE, "index"):
			with self.subTest(route=route):
				self.make_page(route=route)
				self.name_home(route)
				use_shop(self)
				self.assert_opens(SHOP)
				self.leave_no_home()

	def test_every_address_opens_on_the_websites_home_until_the_takeover(self):
		"""The former shop still sells there: nothing moves before the switch, at a second address no more than at the first."""
		self.wait_for_the_takeover(True)
		for route in (ROUTE, "index"):
			for is_default in (1, 0):
				with self.subTest(route=route, is_default=is_default):
					self.make_page(route=route)
					self.name_home(route)
					use_shop(self, is_default=is_default)
					self.assert_opens(WEBSITE)
					self.leave_no_home()


class TestTheHomeAMerchantChooses(HomeCase, ShopRulesCase):
	def setUp(self):
		super().setUp()
		self.choose_the_main_shop(TITLE)
		self.wait_for_the_takeover(False)
		self.leave_no_home()
		self.merchant = frappe.session.user

	def visit(self, name: str = TITLE) -> None:
		"""The shop as the theme's map gives it: the home page of the profile, with its route."""
		super().visit(name)
		profile = frappe.local.website_profile_doc
		profile.home_page = frappe.db.get_value(PROFILE, name, "home_page")
		profile.home_route = profile.home_page and frappe.db.get_value(
			BUILDER_PAGE, profile.home_page, "route"
		)

	def read(self, name: str = TITLE) -> dict:
		frappe.set_user(self.merchant)
		return shops.get_shop(name)

	def assert_home(self, said: str, name: str = TITLE) -> dict:
		"""What the sheet of the shop says its address opens, and what it does open."""
		sheet = self.read(name)
		self.assertEqual(sheet["home"], said)
		self.visit(name)
		self.assert_opens(SHOP if said == "shop" else WEBSITE)
		return sheet

	def choose(self, **values) -> None:
		frappe.set_user(self.merchant)
		shops.save_shop(TITLE, values)
		self.forget_the_pages()

	def test_the_sheet_says_which_home_the_address_opens(self):
		self.assertIsNone(self.assert_home("shop")["website_home"])
		self.make_page()
		self.name_home(ROUTE)
		self.assertEqual(self.assert_home("website")["website_home"], {"title": WORDS, "route": ROUTE})
		self.assertIsNone(self.assert_home("shop", BESIDE)["website_home"])

	def test_the_home_of_the_shop_once_chosen_stays(self):
		for route in (ROUTE, "index"):
			with self.subTest(route=route):
				for doctype in self.get_page_types():
					self.make_page(doctype, route=route)
				self.name_home(route)
				self.choose(home="shop")
				self.assertTrue(self.assert_home("shop")["website_home"], "it can be chosen again")
				self.assert_home("shop", BESIDE)
				self.choose(home="website")
				self.assert_home("website")
				self.leave_no_home()

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_a_page_chosen_for_the_shop_wins_over_both(self):
		page = self.make_page(BUILDER_PAGE)
		self.choose(home="shop")
		self.choose(home_page=page)
		self.assertEqual(self.assert_home("page")["home_page"], page)
		self.assert_home("shop", BESIDE)
		self.choose(home="shop")
		self.assertIsNone(self.assert_home("shop")["home_page"])

	def test_the_shop_given_the_root_before_the_takeover_leads_to_the_former_list(self):
		self.wait_for_the_takeover(True)
		for route in (ROUTE, "index"):
			with self.subTest(route=route):
				self.make_page(route=route)
				self.name_home(route)
				self.choose(home="shop")
				self.visit()
				self.assertEqual(self.open(VISITOR)[1].headers.get("Location"), "/all-products")
				self.leave_no_home()

	def test_an_unknown_home_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.choose(home="zz-nowhere")

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_the_dashboards_home_shows_the_page_a_visitor_meets(self):
		page = self.make_page(BUILDER_PAGE)
		frappe.db.set_value(BUILDER_PAGE, page, "preview", "/files/zz-own-home.webp")
		self.name_home(ROUTE)
		self.visit()
		self.assertEqual(home.get_store_preview(None)["image"], "/files/zz-own-home.webp")
		self.choose(home="shop")
		self.visit()
		self.assertIsNone(home.get_store_preview(None)["image"])


class TestTheHomeThroughTheTakeover(HomeCase, WelcomeCase):
	"""The whole journey: a website with a home and a former shop, taken over, then given to the shop."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.theme_stand_ins = ensure_theme_stand_ins()
		install_fields()
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.db.rollback()
		for doctype in reversed(cls.theme_stand_ins):
			frappe.delete_doc("DocType", doctype, force=True, ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		super().setUp()
		self.leave_no_home()

	def assert_everyone_opens(self, answered_by: str) -> None:
		self.assert_opens(answered_by, users=(VISITOR, BUYER, MERCHANT))
		frappe.set_user("Administrator")

	def take_the_shop_over(self) -> None:
		self.take_over()
		self.assertFalse(takeover.read_awaited(), "the takeover went to its end")
		self.forget_the_pages()

	def test_the_websites_home_stays_until_its_merchant_gives_it_to_the_shop(self):
		self.make_page()
		self.name_home(ROUTE)
		self.assertTrue(takeover.is_awaited())
		self.assert_everyone_opens(WEBSITE)

		self.welcome()
		self.take_the_shop_over()
		self.assert_everyone_opens(WEBSITE)

		with self.run_as(MERCHANT):
			shops.create_shop(TITLE, DOMAIN)
			shops.save_shop(TITLE, {"home": "shop"})
		use_shop(self, TITLE)
		self.assert_everyone_opens(SHOP)
		self.take_the_shop_over()
		self.assert_everyone_opens(SHOP)

	def test_a_website_without_a_home_opens_on_the_shop_once_taken_over(self):
		if takeover.is_serving():
			self.assertEqual(self.open(VISITOR)[1].headers.get("Location"), "/all-products")
		self.welcome()
		self.take_the_shop_over()
		self.assert_everyone_opens(SHOP)
