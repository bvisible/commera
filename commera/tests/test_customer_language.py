# //// Neoffice — added file (no upstream equivalent): a customer who orders from a page speaks that page's language.
import json
import re
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request

from commera import customer_language
from commera.checkout.addresses import get_guest_party
from commera.checkout.prices import apply_market
from commera.customers.party import create_party
from commera.localization.market_prices import MarketPrices
from commera.localization.routing import localize_request
from commera.tests.test_localization import use_storefront_languages
from commera.tests.test_theme_content import FakeTheme

EMAIL = "zz-r2-language@example.com"


class ProfileTheme(FakeTheme):
	"""The theme of a site whose profile adds Italian, read by a call: its address says no language."""

	def __init__(self, language=""):
		super().__init__(language=language)

	def site_languages(self):
		return {"it": {}}


class TestTheLanguageOfACustomer(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe._dict())
		use_storefront_languages(self, "en", published=("en", "de"))

	def ask_in(self, path, **form):
		"""A request of the shop for `path`, as the before_request hook sees it."""
		set_request(method="GET", path=path)
		frappe.local.form_dict = frappe._dict(form)
		localize_request()

	def make_customer(self, language=None):
		customer = frappe.get_doc(
			{
				"doctype": "Customer",
				"customer_name": f"ZZ R2 Lang {frappe.generate_hash(length=6)}",
				"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}),
				"territory": frappe.db.get_value("Territory", {"is_group": 0}),
				"language": language,
			}
		)
		name = customer.insert(ignore_permissions=True).name
		# A new customer is born with the site's default language: an old one may have none.
		frappe.db.set_value("Customer", name, "language", language)
		return name

	def quotation_of(self, customer):
		return frappe.new_doc("Quotation").update({"quotation_to": "Customer", "party_name": customer})

	def test_a_page_asks_in_its_prefix_language_or_the_shops_own(self):
		self.ask_in("/de/cart")
		self.assertEqual(customer_language.get_request_language(), "de")

		self.ask_in("/cart")
		self.assertEqual(customer_language.get_request_language(), "en")

	def test_a_call_asks_in_its_own_language_or_in_none(self):
		set_request(method="POST", path="/api/method/commera.api.cart.update_variant")
		frappe.local.form_dict = frappe._dict(_lang="de")
		self.assertEqual(customer_language.get_request_language(), "de")

		frappe.local.form_dict = frappe._dict()
		self.assertIsNone(customer_language.get_request_language(), "a call that says nothing writes nothing")

		frappe.local.form_dict = frappe._dict(_lang="zz")
		self.assertIsNone(customer_language.get_request_language())

	def test_a_customer_made_from_a_german_page_speaks_german(self):
		self.ask_in("/de/cart")

		customer, _contact = create_party(EMAIL, "ZZ R2 Lang Maker")

		self.assertEqual(frappe.db.get_value("Customer", customer.name, "language"), "de")

	def test_a_customer_made_by_a_request_that_says_nothing_keeps_the_sites_default(self):
		set_request(method="POST", path="/api/method/commera.api.payments.confirm_payment")
		frappe.local.form_dict = frappe._dict()

		customer, _contact = create_party(EMAIL, "ZZ R2 Lang Silent")

		self.assertEqual(
			frappe.db.get_value("Customer", customer.name, "language") or None,
			frappe.new_doc("Customer").language or None,
		)

	def test_a_language_of_the_website_profile_is_the_customers(self):
		self.ask_in("/cart")
		with patch("commera.localization.theme_content.get_language", return_value="de"):
			self.assertEqual(customer_language.get_request_language(), "de")

	def test_a_call_from_a_page_of_the_website_profile_makes_a_customer_who_speaks_its_language(self):
		"""The checkout is a call: its address has no prefix, and Commera does not know the profile's languages."""
		set_request(method="POST", path="/api/method/commera.api.checkout.save_address")
		frappe.local.form_dict = frappe._dict(_lang="it")

		# Only the reading of the languages is stood in: making a customer needs the rest of the installed theme.
		with patch("commera.localization.theme_content.get_engine", return_value=ProfileTheme()):
			customer, _contact = create_party(EMAIL, "ZZ R2 Lang Profile")
			frappe.local.form_dict = frappe._dict(_lang="zz")
			self.assertIsNone(
				customer_language.get_request_language(), "neither the shop's nor the profile's"
			)

		self.assertEqual(frappe.db.get_value("Customer", customer.name, "language"), "it")

	def test_a_page_of_the_website_profile_tells_its_calls_its_language(self):
		"""The body of a call wins over its address: a page that said the shop's own language there made its buyers speak it."""
		self.ask_in("/cart")
		with patch("commera.localization.theme_content.get_engine", return_value=ProfileTheme("it")):
			told = self.get_told_language()
			set_request(method="POST", path="/api/method/commera.api.checkout.save_address")
			frappe.local.form_dict = frappe._dict(_lang=told)
			customer, _contact = create_party(EMAIL, "ZZ R2 Lang Page")

		self.assertEqual(told, "it")
		self.assertEqual(frappe.db.get_value("Customer", customer.name, "language"), "it")

	def call_from_an_italian_page(self):
		"""A call of the checkout of a page in a language of the website profile: only its `_lang` says so."""
		theme = patch("commera.localization.theme_content.get_engine", return_value=ProfileTheme())
		theme.start()
		self.addCleanup(theme.stop)
		set_request(method="POST", path="/api/v2/method/commera.api.storefront.checkout.set_addresses")
		frappe.local.form_dict = frappe._dict(_lang="it")

	def test_a_guest_who_checks_out_from_such_a_page_is_made_in_its_language(self):
		self.call_from_an_italian_page()

		customer, _contact = get_guest_party(EMAIL, billing_address={"first_name": "Zora", "last_name": "Zz"})

		self.assertEqual(frappe.db.get_value("Customer", customer, "language"), "it")

	def test_the_quotation_of_such_a_page_prints_in_its_language(self):
		self.call_from_an_italian_page()
		quotation = frappe.new_doc("Quotation")

		apply_market(quotation, MarketPrices.current())
		self.assertEqual(quotation.language, "it")

		frappe.local.form_dict = frappe._dict()
		apply_market(quotation, MarketPrices.current())
		self.assertEqual(quotation.language, "en")

	def test_a_page_in_a_language_of_the_shop_tells_its_calls_that_one(self):
		self.ask_in("/de/cart")
		with patch("commera.localization.theme_content.get_engine", return_value=ProfileTheme()):
			self.assertEqual(self.get_told_language(), "de")

	def get_told_language(self):
		"""What the script of the page adds to the body of every call."""
		script = frappe.render_template("commera/templates/includes/frappe-call-script.html", {})
		return json.loads(re.search(r"_lang: (\S+),", script)[1])

	def test_a_customer_with_none_gets_the_language_of_the_page_they_order_from(self):
		customer = self.make_customer()
		self.ask_in("/de/cart")

		customer_language.fill(self.quotation_of(customer))

		self.assertEqual(frappe.db.get_value("Customer", customer, "language"), "de")

	def test_a_language_a_customer_has_is_never_overwritten(self):
		customer = self.make_customer("fr")
		self.ask_in("/de/cart")

		customer_language.fill(self.quotation_of(customer))

		self.assertEqual(frappe.db.get_value("Customer", customer, "language"), "fr")

	def test_a_quotation_for_a_lead_or_with_no_party_is_left_alone(self):
		self.ask_in("/de/cart")

		customer_language.fill(
			frappe.new_doc("Quotation").update({"quotation_to": "Lead", "party_name": "X"})
		)
		customer_language.fill(frappe.new_doc("Quotation"))

	def test_a_language_the_site_cannot_print_in_is_not_written(self):
		customer = self.make_customer()
		self.ask_in("/de/cart")

		with patch.object(customer_language, "get_request_language", return_value="zz"):
			customer_language.fill(self.quotation_of(customer))

		self.assertFalse(frappe.db.get_value("Customer", customer, "language"))
