# //// Neoffice — added file (no upstream equivalent): the old shop's other pages lead to what replaced them.
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera import old_addresses
from commera.discovery.merchant_feed import get_product_link
from commera.localization.languages import StorefrontLanguages
from commera.localization.routing import StorefrontRedirect, localize_request
from commera.patches import record_the_retired_pages_of_the_old_shop
from commera.tests import webshop_stand_ins
from commera.webshop_catalog import migration

LEADS_TO = {
	"product_search": "/products",
	"thank-you": "/account/orders",
	"checkout-b2b": "/cart/checkout",
	"gift-cards": "/account/gift-cards",
	"loyalty-points": "/account/loyalty-points",
	"customer-reviews": "/products",
	"my-brand": "/account/catalogues/brand",
	"my-catalogues": "/account/catalogues",
	"my-integration": "/account",
}


class TestTheOldShopsOtherPages(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		created = webshop_stand_ins.ensure()
		cls.addClassCleanup(webshop_stand_ins.drop, created)

	def setUp(self):
		super().setUp()
		frappe.db.delete(old_addresses.DOCTYPE)
		self.addCleanup(frappe.db.rollback)

	def record(self):
		return migration.record_page_redirects()

	def land(self, path):
		"""What a visitor gets for an address of the shop: the before_request hook may send the page on first."""
		set_request(method="GET", path=path)
		frappe.local.form_dict = frappe._dict()
		try:
			localize_request()
		except StorefrontRedirect as moved:
			path = moved.new_url
		return self.visit(path)

	def visit(self, path, query=""):
		set_request(method="GET", path=path, query_string=query)
		frappe.local.form_dict = frappe._dict()
		response = get_response()
		return response.status_code, response.headers.get("Location")

	def test_nothing_moves_until_the_shop_is_switched_over(self):
		for address in LEADS_TO:
			with self.subTest(address):
				self.assertIsNone(old_addresses.find(address, ""))

	def test_each_page_leads_to_its_equivalent_or_to_the_nearest_page(self):
		self.record()

		for address, target in LEADS_TO.items():
			with self.subTest(address):
				self.assertEqual(self.visit(f"/{address}"), (301, target))

	def test_the_terms_of_sale_are_left_to_the_page_that_answers_there(self):
		self.record()

		self.assertIsNone(old_addresses.find("terms-and-conditions", ""))

	def test_what_was_searched_goes_along_under_either_name(self):
		self.record()

		self.assertEqual(self.visit("/product_search", "search=coat"), (301, "/products?search=coat"))
		self.assertEqual(self.visit("/product_search", "q=coat"), (301, "/products?search=coat"))
		self.assertEqual(self.visit("/all-products", "q=coat"), (301, "/products?search=coat"))

	def test_the_order_a_payment_came_back_for_goes_along(self):
		self.record()

		self.assertEqual(
			self.visit("/thank-you", "sales_order=SAL-ORD-2026-00012"),
			(301, "/account/orders/confirmation?order_id=SAL-ORD-2026-00012"),
		)

	def test_the_reviews_of_a_product_lead_to_its_page(self):
		item = self.make_item_with_a_website_item("zz-reviewed-old-route")
		old_addresses.remember("zz-reviewed-old-route", "/products/zz-reviewed-page")
		self.record()

		self.assertEqual(
			self.visit("/customer-reviews", f"web_item={item}"), (301, "/products/zz-reviewed-page")
		)
		self.assertEqual(self.visit("/customer-reviews", "web_item=zz-no-such-item"), (301, "/products"))

	def test_a_language_prefix_is_kept(self):
		self.record()

		with patch("commera.old_addresses.strip_language_prefix", return_value=("fr", "gift-cards")):
			self.assertEqual(self.visit("/fr/gift-cards"), (301, "/fr/account/gift-cards"))

	def test_every_target_answers_a_visitor(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		for target in set(LEADS_TO.values()):
			with self.subTest(target):
				status, location = self.land(target)
				self.assertIn(status, (200, 302), target)
				if status == 302:
					self.assertIn(
						"/account/login", location, "a visitor is asked to sign in, not shown nothing"
					)

	def test_a_second_recording_adds_nothing(self):
		self.record()
		count = frappe.db.count(old_addresses.DOCTYPE)

		self.record()

		self.assertEqual(frappe.db.count(old_addresses.DOCTYPE), count)

	def test_the_patch_gives_a_shop_already_switched_over_its_pages(self):
		old_addresses.remember(old_addresses.OLD_LISTING, "/products")

		record_the_retired_pages_of_the_old_shop.execute()

		for address, target in LEADS_TO.items():
			with self.subTest(address):
				self.assertEqual(old_addresses.get_recorded(address), target)

	def test_the_patch_leaves_a_shop_never_switched_over_alone(self):
		record_the_retired_pages_of_the_old_shop.execute()

		self.assertEqual(frappe.db.count(old_addresses.DOCTYPE), 0)

	def make_item_with_a_website_item(self, route):
		group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
		code = f"ZZ-R2-{frappe.generate_hash(length=8).upper()}"
		frappe.get_doc(
			{"doctype": "Item", "item_code": code, "item_name": code, "item_group": group, "stock_uom": "Nos"}
		).insert(ignore_permissions=True)
		website_item = frappe.get_doc(
			{
				"doctype": "Website Item",
				"item_code": code,
				"web_item_name": code,
				"route": route,
				"published": 0,
			}
		).insert(ignore_permissions=True)
		return website_item.name


class TestTheLanguagesOfTheProfile(IntegrationTestCase):
	def test_the_table_left_by_a_theme_taken_away_gives_no_language(self):
		"""Taking an app away keeps its tables: only the DocType says it is there."""
		exists = frappe.db.exists

		def without_the_theme(doctype, name=None, *args, **kwargs):
			return (
				None
				if (doctype, name) == ("DocType", "Site Language")
				else exists(doctype, name, *args, **kwargs)
			)

		with (
			patch.object(frappe.db, "table_exists", return_value=True),
			patch.object(frappe.db, "exists", side_effect=without_the_theme),
			patch.object(frappe, "get_all", side_effect=frappe.DoesNotExistError),
		):
			self.assertEqual(migration.get_profile_languages(), [])


class TestTheOldGoogleFeeds(IntegrationTestCase):
	"""The address a merchant gave Google Merchant Center holds, whether the webshop's own feed was on or not."""

	def setUp(self):
		super().setUp()
		frappe.db.delete(old_addresses.DOCTYPE)
		self.addCleanup(frappe.db.rollback)

	def answered_at(self, path, query="", method="GET"):
		"""The page that answers this request once the before_request hook has seen it."""
		set_request(method=method, path=path, query_string=query)
		old_addresses.serve_the_old_feeds()
		return frappe.local.request.path

	def test_the_feed_leads_to_commeras_and_each_other_language_to_its_own(self):
		languages = StorefrontLanguages("en", [("fr", True), ("de", False)])

		with (
			patch.object(StorefrontLanguages, "load", return_value=languages),
			patch.object(migration, "get_profile_languages", return_value=["it"], create=True),
		):
			migration.record_page_redirects()

		self.assertEqual(old_addresses.get_recorded("feeds/google.xml"), "/feeds/google-merchant.xml")
		self.assertEqual(old_addresses.get_recorded("feeds/google-fr.xml"), "/fr/feeds/google-merchant.xml")
		self.assertIsNone(old_addresses.get_recorded("feeds/google-de.xml"), "an unpublished language")
		self.assertEqual(old_addresses.get_recorded("feeds/google-it.xml"), "/it/feeds/google-merchant.xml")

	def test_the_old_address_is_answered_by_the_new_feed_with_its_token_before_the_webshops_renderer(self):
		old_addresses.remember("feeds/google.xml", "/feeds/google-merchant.xml")

		self.assertEqual(self.answered_at("/feeds/google.xml", "token=abc123"), "/feeds/google-merchant.xml")
		self.assertEqual(frappe.local.request.args.get("token"), "abc123")
		self.assertEqual(self.answered_at("/feeds/google.xml"), "/feeds/google-merchant.xml")

	def test_the_language_feed_is_answered_in_its_language_with_its_token(self):
		old_addresses.remember("feeds/google-fr.xml", "/fr/feeds/google-merchant.xml")

		self.assertEqual(
			self.answered_at("/feeds/google-fr.xml", "token=abc123"), "/fr/feeds/google-merchant.xml"
		)
		self.assertEqual(frappe.local.request.args.get("token"), "abc123")

	def test_a_language_of_the_website_profile_is_read_from_the_new_address(self):
		try:
			from neoffice_theme import localized
		except ImportError:
			self.skipTest("this site has no Neoffice theme")
		old_addresses.remember("feeds/google-de.xml", "/de/feeds/google-merchant.xml")
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for name in ("content_language", "language_prefix"):
			self.addCleanup(lambda name=name: hasattr(frappe.local, name) and delattr(frappe.local, name))

		with patch.object(localized, "site_languages", return_value={"de": {}}):
			self.assertEqual(
				self.answered_at("/feeds/google-de.xml", "token=abc123"), "/feeds/google-merchant.xml"
			)
			self.assertIn("/de/products/x", get_product_link("x", "One Size", 1))

		self.assertEqual((frappe.local.content_language, frappe.local.lang), ("de", "de"))
		self.assertEqual(frappe.local.request.args.get("token"), "abc123")

	def test_nothing_else_is_answered_by_the_feed(self):
		self.assertEqual(self.answered_at("/feeds/google.xml", "token=abc"), "/feeds/google.xml")
		old_addresses.remember("feeds/google.xml", "/feeds/google-merchant.xml")

		self.assertEqual(self.answered_at("/feeds/google.xml", method="POST"), "/feeds/google.xml")
		self.assertEqual(
			self.answered_at("/feeds/google-merchant.xml", "token=abc"), "/feeds/google-merchant.xml"
		)
		self.assertEqual(self.answered_at("/products"), "/products")

	def test_the_hook_is_registered_on_a_site_that_runs_commera(self):
		self.assertIn(
			"commera.old_addresses.serve_the_old_feeds",
			frappe.get_hooks("before_request", app_name="commera"),
		)

	def test_the_patch_gives_a_shop_already_switched_over_its_feed(self):
		old_addresses.remember(old_addresses.OLD_LISTING, "/products")

		record_the_retired_pages_of_the_old_shop.execute()

		self.assertEqual(old_addresses.get_recorded("feeds/google.xml"), "/feeds/google-merchant.xml")
