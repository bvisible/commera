# //// Neoffice — added file (no upstream equivalent)

# The shop's names and texts come from the Neoffice theme's content translations (`/de/...`). The bench has no
# theme: a stand-in module takes the place of `neoffice_theme.localized`.

import importlib
import json
import sys
import types
from contextlib import contextmanager, suppress
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import storefront_cache as sfc
from commera.localization import get_localization, theme_content, theme_store
from commera.localization.date_formats import DateFormats
from commera.localization.formatter import Formatter
from commera.merchant_feed import MerchantFeed
from commera.product_collections import add_category_collection
from commera.sdk import catalog
from commera.sdk.lines import LineProducts
from commera.shop_data import translate_categories
from commera.shop_themes.storefront_header import render_storefront_header
from commera.tests import webshop_stand_ins
from commera.tests.test_localization import (  # //// Neoffice
	STOREFRONT_CONFIG_PATTERN,
	use_storefront_languages,
)
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.utils import get_product_list
from commera.webshop_catalog.fields import install_fields


class FakeTheme:
	"""Stands in for `neoffice_theme.localized`: `rows` is {(doctype, name, fieldname): text}."""

	def __init__(self, language="de", rows=None, fails=False):
		self.language = language
		self.rows = rows or {}
		self.fails = fails
		self.reads = []

	def content_language(self):
		return self.language

	def cache_suffix(self):
		return f":{self.language}" if self.language else ""

	def get_translations(self, ref_doctype, names, fieldnames, language=None, row_names=None):
		if self.fails:
			raise RuntimeError("the theme is down")
		self.reads.append((ref_doctype, tuple(names), tuple(fieldnames)))
		return {
			(name, "", fieldname): self.rows[(ref_doctype, name, fieldname)]
			for name in names
			for fieldname in fieldnames
			if self.rows.get((ref_doctype, name, fieldname))
		}


@contextmanager
def theme_installed(theme):
	# a developer site reads each app's hooks anew: the real ones stay importable under the stand-in
	with suppress(ImportError):
		importlib.import_module("neoffice_theme.hooks")
	package = types.ModuleType("neoffice_theme")
	package.__file__ = __file__  # frappe._ reads an installed app's folder while the stand-in is in place
	package.localized = theme
	with patch.dict(sys.modules, {"neoffice_theme": package, "neoffice_theme.localized": theme}):
		yield theme


@contextmanager
def theme_absent():
	with patch.dict(sys.modules, {"neoffice_theme": None}):
		yield


class TestThemeContentOnTheShop(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()
		install_fields("descriptions")
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		# A failing theme is left alone for the rest of a request; a test process is one long request.
		self.addCleanup(frappe.local.cache.pop, theme_content.FAILED_FLAG, None)
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		# //// Neoffice — a colour with no price cannot go online (e3ef9e28), and a Website Item follows its colour:
		# //// the one made below would be unticked again.
		for item_code in self.size_item_codes:
			self.set_price(item_code, 10)
		self.website_item = self.make_website_item(
			self.item_template,
			web_item_name="Printer",
			short_description="Short",
			web_long_description="<p>Long</p>",
		)
		self.brand = self.make_brand()
		frappe.db.set_value("Item", self.item_template, "brand", self.brand)
		frappe.db.set_value("Item", self.item_template, "custom_long_description", "<p>Long</p>")
		frappe.db.set_value("Item", self.item_template, "custom_short_description", "Short")
		frappe.clear_document_cache("Item", self.item_template)
		self.rows = {
			("Website Item", self.website_item, "web_item_name"): "Drucker",
			("Website Item", self.website_item, "short_description"): "Kurz",
			("Website Item", self.website_item, "web_long_description"): "<p>Lang</p>",
			("Website Item", self.website_item, "seo_title"): "Drucker kaufen",
			("Brand", self.brand, "name"): "Marke",
			("Item Group", self.item_group, "name"): "Gruppe",
		}

	def make_website_item(self, item_code, **fields):
		return (
			frappe.get_doc({"doctype": "Website Item", "item_code": item_code, "published": 1, **fields})
			.insert(ignore_permissions=True)
			.name
		)

	def make_brand(self):
		brand = frappe.get_doc({"doctype": "Brand", "brand": f"Onboarding Brand {self.suffix}"})
		return brand.insert(ignore_permissions=True).name

	@contextmanager
	def in_german(self, rows=None, fails=False):
		"""The visitor reads German and the theme holds `self.rows`."""
		theme = FakeTheme("de", self.rows if rows is None else rows, fails=fails)
		with theme_installed(theme):
			yield theme

	def get_card(self):
		return catalog.get_product_cards(get_product_list(product_list=[self.variant.name]))[0]

	def get_product(self):
		return catalog.get_product(self.variant.route)

	# --- what a visitor reads ----------------------------------------------------------------------------------

	def test_a_page_with_no_long_text_shows_the_german_description_of_the_item(self):
		frappe.db.set_value("Item", self.item_template, "custom_long_description", "")
		frappe.db.set_value("Item", self.item_template, "description", "<p>Toner</p>")
		frappe.clear_document_cache("Item", self.item_template)
		rows = {**self.rows, ("Item", self.item_template, "description"): "<p>Tinte</p>"}
		with self.in_german(rows):
			self.assertEqual(self.get_product()["description_html"], "<p>Tinte</p>")

	def test_the_translations_screen_offers_the_description_the_page_shows(self):
		frappe.db.set_value("Website Item", self.website_item, "web_long_description", "<p>Web long</p>")
		frappe.db.set_value("Item", self.item_template, "description", "<p>Toner</p>")
		# the webshop's long text is on the page: its source is the one the theme translates, on the Website Item
		shown, saved = self.screen_description()
		self.assertEqual(shown, ["<p>Web long</p>"])
		self.assertEqual(saved, [("Website Item", self.website_item, "web_long_description", "de", "X", "")])

		# no long text: the page shows the item's description
		frappe.db.set_value("Item", self.item_template, "custom_long_description", "")
		shown, saved = self.screen_description()
		self.assertEqual(shown, ["<p>Toner</p>"])
		self.assertEqual(saved, [("Item", self.item_template, "description", "de", "X", "")])

		# a long text the theme has no source for: offering it would write what no page reads
		frappe.db.set_value("Item", self.item_template, "custom_long_description", "<p>Long</p>")
		frappe.db.set_value("Website Item", self.website_item, "web_long_description", "")
		self.assertEqual(self.screen_description(), ([], []))

	def screen_description(self) -> tuple[list, list]:
		"""The sources the Translations screen shows for the product's description, and what writing it saves."""
		# imported here: that module takes its fake theme from this one
		from commera.tests.test_theme_shop_texts import FakeShopStore, theme_installed

		store = FakeShopStore()
		# //// Neoffice — the theme holds the shop's translations only if it speaks every language the shop speaks: the
		# //// bench site also holds Arabic from other tests, which the stand-in store (German alone) lacks.
		use_storefront_languages(self, "en", published=("en",))
		switch = patch.dict(frappe.local.conf, {"commera_active": 1})
		with switch, theme_installed(store=store):
			resource = theme_store.get_resource("product")
			page = resource.list_entries("de", filters={"name": self.variant.name})
			shown = [entry.source for entry in page.entries if entry.field == "description"]
			if shown:
				resource.write(self.variant.name, "description", "de", "X")
		return shown, store.saved

	def test_the_card_shows_the_german_name(self):
		with self.in_german():
			self.assertEqual(self.get_card()["title"], "Drucker")

	def test_the_card_shows_the_german_brand_but_a_filter_keeps_the_brand(self):
		with self.in_german():
			card = self.get_card()

		self.assertEqual(card["vendor"], "Marke")
		self.assertEqual(frappe.db.get_value("Item", self.item_template, "brand"), self.brand)

	def test_the_page_shows_the_german_name_texts_and_brand(self):
		with self.in_german():
			product = self.get_product()

		self.assertEqual(product["title"], "Drucker")
		self.assertEqual(product["vendor"], "Marke")
		self.assertEqual(product["description_html"], "<p>Lang</p>")
		self.assertEqual(product["content"]["short_description"], "Kurz")
		self.assertEqual(product["seo"]["title"], "Drucker kaufen")

	def test_a_text_with_no_translation_stays_the_source_never_empty(self):
		rows = {key: text for key, text in self.rows.items() if key[2] != "web_long_description"}
		rows[("Website Item", self.website_item, "web_item_name")] = ""

		with self.in_german(rows=rows):
			product = self.get_product()

		self.assertEqual(
			product["title"],
			frappe.db.get_value("Style Attribute Variant", self.variant.name, "display_name"),
		)
		self.assertEqual(product["description_html"], "<p>Long</p>")

	def test_a_brand_with_no_translation_keeps_its_name(self):
		rows = {key: text for key, text in self.rows.items() if key[0] != "Brand"}

		with self.in_german(rows=rows):
			self.assertEqual(self.get_card()["vendor"], self.brand)

	def test_the_name_of_the_first_published_variant_serves_a_template_with_no_website_item(self):
		frappe.db.delete("Website Item", {"name": self.website_item})
		first = self.make_website_item(self.size_item_codes[0], web_item_name="Printer size")
		rows = {("Website Item", first, "web_item_name"): "Drucker Größe"}

		with self.in_german(rows=rows):
			self.assertEqual(self.get_card()["title"], "Drucker Größe")

	def test_a_website_item_taken_off_translates_nothing(self):
		frappe.db.set_value("Website Item", self.website_item, "published", 0)

		with self.in_german():
			self.assertNotEqual(self.get_card()["title"], "Drucker")

	def test_the_category_shows_the_german_name(self):
		# //// Neoffice — where the site has the shop's switch, only a category ticked « On the shop » has a page.
		if frappe.get_meta("Item Group").has_field("show_in_website"):
			frappe.db.set_value("Item Group", self.item_group, "show_in_website", 1)
		collection = add_category_collection(self.item_group)
		slug = frappe.db.get_value("Commera Collection", collection, "route_slug")

		with self.in_german():
			shown = catalog.get_collection(slug)
			labelled = translate_categories([{"name": collection, "label": self.item_group}])

		self.assertEqual(shown["title"], "Gruppe")
		self.assertEqual(labelled[0]["label"], "Gruppe")

	def test_a_category_that_mirrors_no_item_group_keeps_its_title(self):
		with self.in_german():
			labelled = translate_categories([{"name": "Season", "label": "Season (collection)"}])

		self.assertEqual(labelled[0]["label"], "Season (collection)")

	def test_the_cart_names_its_lines_in_german(self):
		code = self.size_item_codes[0]
		with self.in_german():
			title = LineProducts([code]).get_title(code, "Item name")

		self.assertTrue(title.startswith("Drucker"), title)

	def test_the_cart_keeps_the_item_name_in_the_shops_own_language(self):
		code = self.size_item_codes[0]

		self.assertEqual(LineProducts([code]).get_title(code, "Item name"), "Item name")

	# --- nothing changes without the theme or a language --------------------------------------------------------

	def test_the_shops_promise_under_the_buy_buttons_reads_in_german(self):
		for field, text in (
			("custom_delivery_delay", "2 to 4 working days"),
			("custom_promise_note", "Packed by hand"),
		):
			frappe.db.set_single_value("Commera Settings", field, text)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		rows = {
			**self.rows,
			("Commera Settings", "Commera Settings", "custom_delivery_delay"): "2 bis 4 Werktage",
			("Commera Settings", "Commera Settings", "custom_promise_note"): "Von Hand verpackt",
		}

		with self.in_german(rows):
			german = self.get_product()["trust"]
		source = self.get_product()["trust"]

		self.assertEqual(german["delivery_delay"], "2 bis 4 Werktage")
		self.assertEqual(german["note"], "Von Hand verpackt")
		self.assertEqual(source["delivery_delay"], "2 to 4 working days")
		self.assertEqual(source["note"], "Packed by hand")

	def test_without_the_theme_nothing_changes_and_nothing_fails(self):
		before = self.get_product()

		with theme_absent():
			after = self.get_product()
			self.assertEqual(theme_content.get_cache_suffix(), "")

		self.assertEqual(after["title"], before["title"])
		self.assertEqual(after["vendor"], before["vendor"])

	def test_in_the_sites_own_language_the_source_shows(self):
		before = self.get_product()

		with theme_installed(FakeTheme(None, self.rows)):
			after = self.get_product()

		self.assertEqual(after["title"], before["title"])
		self.assertEqual(after["vendor"], before["vendor"])

	def test_a_theme_that_fails_costs_the_translation_never_the_page(self):
		before = self.get_product()

		with patch.object(frappe, "log_error") as log_error, self.in_german(fails=True):
			after = self.get_product()

		self.assertEqual(after["title"], before["title"])
		self.assertTrue(log_error.called)
		title, message = log_error.call_args.args[:2]
		self.assertLessEqual(len(title), 140)
		self.assertIn("RuntimeError", message)

	def test_a_list_reads_the_theme_once_per_kind_of_text(self):
		with self.in_german() as theme:
			self.get_card()

		kinds = [(doctype, fields) for doctype, _names, fields in theme.reads]
		self.assertEqual(len(kinds), len(set(kinds)), kinds)


class TestThemeContentInTheCaches(UnitTestCase):
	def setUp(self):
		super().setUp()
		frappe.flags.enable_storefront_cache_in_test = True
		sfc.clear_all_storefront_caches()

	def tearDown(self):
		frappe.flags.enable_storefront_cache_in_test = False
		sfc.clear_all_storefront_caches()
		if hasattr(frappe.local, "request"):
			delattr(frappe.local, "request")
		super().tearDown()

	def get_request(self, path="/products"):
		frappe.local.request = Request(EnvironBuilder(path=path, method="GET").get_environ())

	def test_the_locale_of_a_cache_carries_the_language_of_the_theme(self):
		plain = sfc._locale_context()
		with theme_installed(FakeTheme("de")):
			german = sfc._locale_context()
		with theme_installed(FakeTheme(None)):
			own_language = sfc._locale_context()

		self.assertEqual(own_language, plain)
		self.assertEqual(german, (plain[0] + ":de", *plain[1:]))

	def test_the_dates_of_a_page_are_written_in_the_language_of_the_theme(self):
		"""The reviews of a German page said "22 déc. 2026": Commera does not list the languages of the theme."""
		german = DateFormats.for_language("de").as_dict()

		# the page template needs every installed app to be a real package: only the way to the theme is replaced
		with patch.object(theme_content, "get_engine", return_value=FakeTheme("de")):
			header = render_storefront_header()
			self.assertEqual(Formatter.current().date("2026-12-22"), "22.12.2026")
		self.assertEqual(
			json.loads(STOREFRONT_CONFIG_PATTERN.search(header).group(1))["date_formats"], german
		)
		with patch.object(theme_content, "get_engine", return_value=None):
			header = render_storefront_header()
		own = DateFormats.for_language(get_localization().language.code).as_dict()
		self.assertEqual(json.loads(STOREFRONT_CONFIG_PATTERN.search(header).group(1))["date_formats"], own)

	def test_a_german_page_and_a_french_page_never_share_a_cache_entry(self):
		self.addCleanup(frappe.set_user, frappe.session.user)
		frappe.set_user("Guest")
		self.get_request()
		with patch("commera.storefront_access.is_storefront_published", return_value=True):
			plain = sfc._ssr_cache_key("products")
			with theme_installed(FakeTheme("de")):
				german = sfc._ssr_cache_key("products")
			with theme_installed(FakeTheme(None)):
				own_language = sfc._ssr_cache_key("products")
			# The before_request hook builds the key from the localization it has just resolved.
			localized = SimpleNamespace(localization=get_localization())
			plain_page = sfc._ssr_cache_key("products", localized=localized)
			with theme_installed(FakeTheme("de")):
				german_page = sfc._ssr_cache_key("products", localized=localized)

		self.assertNotEqual(german, plain)
		self.assertEqual(own_language, plain)
		self.assertNotEqual(german_page, plain_page)
		self.assertEqual(plain_page, plain)

	def test_an_answer_is_cached_per_language_and_comes_back_for_each(self):
		calls = []

		def compute():
			calls.append(sfc._locale_context())
			return {"title": "Drucker" if sfc._locale_context()[0].endswith(":de") else "Imprimante"}

		def read(theme):
			with theme_installed(theme):
				return sfc.get_or_compute("theme_content_test", ("k",), ("catalog",), compute, ttl=30)

		german = read(FakeTheme("de"))
		french = read(FakeTheme(None))
		german_again = read(FakeTheme("de"))
		french_again = read(FakeTheme(None))

		self.assertEqual([german, french], [{"title": "Drucker"}, {"title": "Imprimante"}])
		self.assertEqual([german_again, french_again], [german, french])
		self.assertEqual(len(calls), 2)

	def test_the_feed_of_a_language_of_the_theme_has_a_key_of_its_own(self):
		feed = SimpleNamespace(prices=SimpleNamespace(handle="primary", cache_key="prices"))
		plain = MerchantFeed.get_cache_key(feed)

		with theme_installed(FakeTheme("de")):
			german = MerchantFeed.get_cache_key(feed)
		with theme_installed(FakeTheme(None)):
			own_language = MerchantFeed.get_cache_key(feed)

		self.assertNotEqual(german, plain)
		self.assertEqual(own_language, plain)
