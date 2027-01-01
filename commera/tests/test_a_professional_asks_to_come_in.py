# //// Neoffice — added file (no upstream equivalent)
"""A shop for businesses that is closed to visitors opens one page to them: the request of an account. Proved as a visitor
and as an account the shop refused, on the page, on its method, and on what a request gives before the shop agrees."""

import re
import sys
import types
from contextlib import contextmanager
from unittest.mock import Mock, patch

import frappe

from commera import guest_forms, guest_gates, hooks, shop
from commera.api.storefront import business_account
from commera.b2b import account_request, visitor_request
from commera.customers.sign_in import SIGNUP, create_shopper_user, enqueue_shopper_otp
from commera.sdk import shop as sdk_shop
from commera.tests.guest_gate_support import CUSTOMER, VISITOR, prints_a_price, set_gate
from commera.tests.shop_support import use_shop
from commera.tests.stand_ins import stand_in
from commera.tests.test_guest_gates import PageCase, call_api
from commera.tests.test_localization import use_storefront_languages

PAGE = "/b2b/request"
SEND = "commera.api.storefront.business_account.send_request"
OPEN_FORM = "commera.api.storefront.guest_forms.open_form"
NEWCOMER = "zz-pro-newcomer@example.com"
FIELDS = {
	"company_name": "ZZ Door SA",
	"first_name": "Ada",
	"last_name": "Door",
	"email": NEWCOMER,
	"phone": "+41 21 000 00 00",
	"tax_id": "CHE-100.000.001",
	"website": "https://door.example.com",
	"address_line1": "Rue du Lac",
	"house_number": "4",
	"pincode": "1003",
	"city": "Lausanne",
	"country": "Switzerland",
	"message": "We sell shoes in two shops.",
}
PROOF = {"token": "T1", "elapsed": "9000", "captcha": ""}
RECEIVED = {"status": "success", "reason": "ok"}


@contextmanager
def theme_that(files=None, sees=None, refused_on=None):
	"""The theme that keeps the requests: `files` answers a filing, `sees` is what its guard says of the sending. Gives
	(filing, guard, holding) to read what reached each."""
	filing = Mock(return_value=files or RECEIVED)
	guard = Mock(return_value=frappe._dict({"repeated": False, "reasons": [], **(sees or {})}))
	holding = Mock()
	module = types.ModuleType("neoffice_theme.b2b_requests")
	module.file_account_request = filing
	package = sys.modules.get("neoffice_theme") or types.ModuleType("neoffice_theme")
	with (
		stand_in({"neoffice_theme": package, module.__name__: module}),
		patch.object(visitor_request, "theme_installed", return_value=True),
		patch.object(account_request, "get_refusal", return_value=refused_on),
		patch.object(guest_forms, "check", guard),
		patch.object(guest_forms, "hold", holding),
	):
		yield filing, guard, holding


class ProfessionalCase(PageCase):
	def setUp(self):
		super().setUp()
		self.enterContext(patch.object(visitor_request, "theme_installed", return_value=True))
		# Each test sends from a connection of its own: the calls of one are not counted with those of another.
		self.enterContext(
			patch.object(frappe.local, "request_ip", frappe.generate_hash(length=12), create=True)
		)

	def close(self, business: int = 1) -> None:
		"""A shop for signed-in customers, reserved for businesses or not."""
		use_shop(self, b2b_only=business)
		set_gate(custom_login_required=1)

	def read(self, address: str = PAGE, user: str = VISITOR) -> str:
		response = self.answer(address, user)
		self.assertEqual(response.status_code, 200)
		return response.get_data(as_text=True)


class TestTheOnePageThatOpens(ProfessionalCase):
	def test_a_visitor_opens_the_request_in_every_language_however_it_is_typed(self):
		use_storefront_languages(self, "en", published=("en", "de"))
		self.close()
		for prefix in ("", "/de"):
			for typed in ("", " ", "/"):
				with self.subTest(address=prefix + PAGE + typed):
					# The site may first take away what was typed after the address.
					self.assertIn(self.ask(prefix + PAGE + typed), (200, 301, 302, 308))
			self.assertIn("pro_account_request", self.read(prefix + PAGE))

	def test_nothing_else_of_the_shop_opens_with_it(self):
		self.close()
		for address in (
			"/",
			"/b2b",
			"/b2b/apply",
			"/b2b/request/products",
			"/b2b/request/../apply",
			"/b2b/requests",
			"/products",
			f"/products/{self.route}",
			"/cart",
			"/account/orders",
			"/llms.txt",
		):
			with self.subTest(address=address):
				self.assertIn(self.ask(address), (403, 404))

	def test_a_shop_open_to_everybody_who_signs_up_keeps_it_closed(self):
		self.close(business=0)
		self.assertEqual(self.ask(PAGE), 403)

	def test_a_shop_closed_for_now_keeps_it_open_and_one_not_open_yet_does_not(self):
		self.close()
		set_gate(custom_maintenance=1)
		self.assertEqual(self.ask(PAGE), 200)
		set_gate(custom_maintenance=0, storefront_published=0)
		self.assertEqual(self.ask(PAGE), 503)

	def test_the_closed_page_and_the_sign_in_lead_to_it(self):
		self.close()
		for address, status in (("/products", 403), ("/account/login", 200)):
			with self.subTest(address=address):
				response = self.answer(address)
				self.assertEqual(response.status_code, status)
				self.assertIn('href="/b2b/request"', response.get_data(as_text=True))

	def test_the_closed_page_says_the_language_it_is_written_in(self):
		use_storefront_languages(self, "de", published=("de", "ar"))
		self.close()
		for address, language, direction in (("/products", "de", "ltr"), ("/ar/products", "ar", "rtl")):
			with self.subTest(address=address):
				page = self.answer(address).get_data(as_text=True)
				self.assertRegex(page, f'<html[^>]* lang="{language}" dir="{direction}"')

	def test_the_sign_in_page_of_a_closed_shop_promises_no_catalogue(self):
		use_shop(self, b2b_only=1)
		self.assertIn("The catalogue can be seen without an account.", self.read("/account/login"))
		set_gate(custom_login_required=1)
		page = self.read("/account/login")
		self.assertNotIn("The catalogue can be seen without an account.", page)
		self.assertIn("Sign in to see the shop.", page)

	def test_a_closed_shop_open_to_every_customer_offers_no_professional_door(self):
		self.close(business=0)
		self.assertNotIn("b2b/request", self.answer("/products").get_data(as_text=True))


class TestThePageShowsNothingOfTheCatalogue(ProfessionalCase):
	def setUp(self):
		super().setUp()
		menu = [
			{"label": "ZZ Secret boots", "href": "/products?category=zz-secret-boots", "children": []},
			{
				"label": "ZZ Ranges",
				"href": "",
				"children": [{"label": "ZZ Hidden range", "href": "/ct/zz-hidden", "children": []}],
			},
			{"label": "ZZ Who we are", "href": "/zz-who-we-are", "children": []},
			{"label": "ZZ Magazine", "href": "https://magazine.example.com/products", "children": []},
		]
		self.items = [self.make_item(node) for node in menu]

	def make_item(self, node):
		return {
			"title": node["label"],
			"type": "url",
			"target": node["href"],
			"url": node["href"] or None,
			"items": [self.make_item(child) for child in node["children"]],
		}

	def titles(self, items):
		return [title for item in items for title in (item["title"], *self.titles(item["items"]))]

	def test_no_price_no_product_and_no_way_to_the_catalogue(self):
		self.close()
		# A website of the Builder puts its own bar on every page, the menu its merchant wrote with it: not the shop's.
		page = re.sub(r'<header class="site-header.*?</header>', "", self.read(), flags=re.DOTALL)
		self.assertFalse(prints_a_price(page))
		self.assertNotIn(self.route, page)
		self.assertNotIn(self.variant.display_name, page)
		self.assertNotRegex(page, r'(href|action)="[^"]*/(products|cart|ct|account/wishlist)\b')
		self.assertNotIn("Search products", page)
		self.assertNotIn("Back to the catalogue", page)
		self.assertNotIn("search_term_string", page)
		self.assertIn('href="/account/login"', page)

	def test_where_the_catalogue_is_open_the_page_still_leads_back_to_it(self):
		use_shop(self, b2b_only=1)
		page = self.read()
		self.assertIn("Back to the catalogue", page)
		self.assertIn("Search products", page)

	def test_the_menus_of_a_closed_shop_keep_the_links_that_open(self):
		with patch.object(sdk_shop, "get_main_menu_items", return_value=self.items):
			self.as_user(VISITOR)
			self.assertIn("ZZ Secret boots", self.titles(sdk_shop.get_menu("main-menu")["items"]))
			self.close()
			shown = self.titles(sdk_shop.get_menu("main-menu")["items"])
			self.assertEqual(shown, ["ZZ Who we are", "ZZ Magazine"])
			self.as_user(CUSTOMER)
			self.assertIn("ZZ Hidden range", self.titles(sdk_shop.get_menu("main-menu")["items"]))

	def test_the_foot_of_a_closed_shop_keeps_them_too(self):
		column = {
			"title": "ZZ Column",
			"links": [{"title": item["title"], "url": item["url"]} for item in self.items if item["url"]],
		}
		with patch.object(sdk_shop, "get_footer_sections", return_value=[column]):
			self.as_user(VISITOR)
			self.close()
			shown = self.titles(sdk_shop.get_menu("footer")["items"])
		self.assertEqual(shown, ["ZZ Column", "ZZ Who we are", "ZZ Magazine"])


class TestTheRequestIsSent(ProfessionalCase):
	def send(self, **values):
		self.as_user(VISITOR)
		return business_account.send_request(**{**FIELDS, **PROOF, **values})

	def test_the_methods_of_the_form_answer_in_the_closed_shop(self):
		self.close()
		for method in (OPEN_FORM, SEND):
			with self.subTest(method=method):
				call_api(VISITOR, method)

	def test_the_request_goes_through_the_common_guard_and_is_filed_for_the_shop(self):
		self.close()
		with theme_that() as (filing, guard, holding):
			self.assertIsNone(self.send())
		(form,), seen = guard.call_args
		self.assertEqual(form, guest_forms.ACCOUNT)
		self.assertEqual((seen["email"], seen["token"], seen["elapsed"]), (NEWCOMER, "T1", "9000"))
		self.assertEqual(filing.call_args.kwargs, FIELDS)
		holding.assert_not_called()

	def test_the_page_may_open_that_form(self):
		self.assertIn(guest_forms.ACCOUNT, guest_forms.FORMS)

	def test_a_sending_that_looks_like_a_scripts_is_held_whole_and_answered_like_any_other(self):
		self.close()
		with theme_that(sees={"reasons": ["token missing"]}) as (filing, _guard, holding):
			self.assertIsNone(self.send())
		filing.assert_not_called()
		(reasons,), kept = holding.call_args
		self.assertEqual(reasons, ["token missing"])
		self.assertEqual(kept["email"], NEWCOMER)
		for value in FIELDS.values():
			self.assertIn(value, kept["text"])

	def test_the_same_request_twice_is_filed_once_and_a_corrected_one_is_another(self):
		self.close()
		with theme_that(sees={"repeated": True}) as (filing, _guard, holding):
			self.assertIsNone(self.send())
			filing.assert_not_called()
			holding.assert_not_called()
		about = []
		for values, refused_on in (({}, None), ({"house_number": "5"}, None), ({}, "2026-12-23 10:00:00")):
			with theme_that(refused_on=refused_on) as (_filing, guard, _holding):
				self.send(**values)
				about.append(guard.call_args.kwargs["about"])
		self.assertEqual(len(set(about)), 3)

	def test_what_is_missing_or_wrong_is_said_before_the_guard_counts_anything(self):
		self.close()
		for values in (
			{"company_name": " "},
			{"house_number": ""},
			{"email": "ada"},
			{"message": "x" * 2001},
		):
			with (
				self.subTest(values=list(values)),
				theme_that() as (filing, guard, _holding),
				self.assertRaises(frappe.ValidationError),
			):
				self.send(**values)
			guard.assert_not_called()
			filing.assert_not_called()

	def test_a_refusal_of_the_theme_is_said_to_the_visitor(self):
		self.close()
		answer = {"status": "error", "reason": "Too many applications. Please try again later."}
		with theme_that(files=answer), self.assertRaisesRegex(frappe.ValidationError, "Too many"):
			self.send()

	def test_no_request_is_taken_where_its_page_is_closed(self):
		for case, prepare in {
			"a shop open to every customer who signs in": lambda: self.close(business=0),
		}.items():
			prepare()
			with (
				self.subTest(case=case),
				theme_that() as (filing, guard, _holding),
				self.assertRaises(frappe.DoesNotExistError),
			):
				self.send()
			guard.assert_not_called()
			filing.assert_not_called()


class TestARequestGivesNoAccess(ProfessionalCase):
	def test_before_the_shop_agrees_there_is_no_account_no_customer_and_no_way_in(self):
		self.close()
		with theme_that():
			self.as_user(VISITOR)
			business_account.send_request(**FIELDS, **PROOF)
		self.assertFalse(frappe.db.exists("User", NEWCOMER))
		self.assertFalse(frappe.db.exists("Customer", {"customer_name": FIELDS["company_name"]}))
		self.assertEqual(guest_gates.get_closure(), "login")
		self.assertEqual(self.ask("/products"), 403)
		with self.assertRaises(frappe.PermissionError):
			enqueue_shopper_otp(NEWCOMER, signup=True, purpose=SIGNUP)
		with self.assertRaises(frappe.PermissionError):
			create_shopper_user(NEWCOMER, "ZZ Newcomer")

	def test_what_the_page_opens_is_the_same_for_the_address_the_shop_refused(self):
		"""Refused, he has no session here: a visitor like any other, who may ask again and enter nowhere."""
		self.close()
		with theme_that(refused_on="2026-12-23 10:00:00") as (filing, _guard, _holding):
			self.as_user(VISITOR)
			self.assertIsNone(business_account.send_request(**FIELDS, **PROOF))
			filing.assert_called_once()
		self.assertEqual(self.ask(PAGE), 200)
		self.assertEqual(self.ask("/products"), 403)


class TestASessionOpenBeforeTheRefusal(ProfessionalCase):
	"""The theme asks who may sign in at the sign-in alone. An account whose approval was taken back, or signed in before
	the shop was reserved, has no session here either: it is the visitor who reads this one page."""

	def ask_the_door(self, admitted: bool, user: str = CUSTOMER):
		"""One request of `user`. Gives (sign-in rule, closed session) to read what reached each."""

		def rule(login_manager):
			if not admitted:
				frappe.throw("Reserved", frappe.AuthenticationError)

		asked = Mock(side_effect=rule)
		module = types.ModuleType("neoffice_theme.website_profiles")
		module.check_website_profile_login = asked
		package = sys.modules.get("neoffice_theme") or types.ModuleType("neoffice_theme")
		manager = Mock()
		self.as_user(user)
		with (
			stand_in({"neoffice_theme": package, module.__name__: module}),
			patch.object(frappe.local, "login_manager", manager, create=True),
			patch.object(frappe.local, "form_dict", frappe._dict(category="boots")),
			patch.object(frappe.db, "commit"),
		):
			shop.close_refused_session()
			self.assertEqual(frappe.form_dict.category, "boots")
		return asked, manager.logout

	def test_an_account_the_shop_does_not_admit_becomes_a_visitor(self):
		self.close()
		said = len(frappe.local.message_log)
		asked, closed = self.ask_the_door(admitted=False)
		self.assertEqual(asked.call_args.args[0].user, CUSTOMER)
		closed.assert_called_once()
		self.assertEqual(frappe.session.user, VISITOR)
		self.assertEqual(len(frappe.local.message_log), said)
		self.assertEqual(guest_gates.get_closure(), "login")

	def test_an_account_it_admits_keeps_its_session(self):
		self.close()
		_asked, closed = self.ask_the_door(admitted=True)
		closed.assert_not_called()
		self.assertEqual(frappe.session.user, CUSTOMER)
		self.assertIsNone(guest_gates.get_closure())

	def test_nobody_is_asked_for_in_a_shop_open_to_every_customer_nor_for_a_visitor(self):
		self.close()
		self.ask_the_door(admitted=False, user=VISITOR)[0].assert_not_called()
		self.close(business=0)
		asked, closed = self.ask_the_door(admitted=False)
		asked.assert_not_called()
		closed.assert_not_called()

	def test_every_request_passes_there_before_a_page_or_a_method_reads_who_asks(self):
		steps = hooks.before_request
		self.assertLess(
			steps.index("commera.shop.close_refused_session"),
			steps.index("commera.localization.routing.localize_request"),
		)


class TestTheSitesOwnSignIn(ProfessionalCase):
	"""/login, the site's own page, names the theme's older form: the shop's leads to the page this shop opens."""

	OLD_FORM = "/business-account"

	def leads_to(self, **context):
		context = frappe._dict(context)
		self.as_user(VISITOR)
		account_request.name_the_page(context)
		return context.get("b2b_account_request_url")

	def test_it_leads_to_the_page_of_the_shop(self):
		self.close()
		self.assertEqual(self.leads_to(b2b_account_request_url=self.OLD_FORM), PAGE)
		self.assertIn("commera.b2b.account_request.name_the_page", hooks.update_website_context)

	def test_a_page_that_names_none_gets_none_and_a_shop_not_open_yet_keeps_the_sites(self):
		self.close()
		self.assertIsNone(self.leads_to())
		set_gate(custom_maintenance=1)
		self.assertEqual(self.leads_to(b2b_account_request_url=self.OLD_FORM), PAGE)
		set_gate(custom_maintenance=0, storefront_published=0)
		self.assertEqual(self.leads_to(b2b_account_request_url=self.OLD_FORM), self.OLD_FORM)
