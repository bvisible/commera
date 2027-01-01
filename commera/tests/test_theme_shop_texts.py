# //// Neoffice — added file (no upstream equivalent)

# The shop's own texts are read from and written to the theme's translations.
# The CI bench has no theme: stand-ins take the place of `neoffice_theme.localized` and `.translation.shop`.

import importlib
import sys
import types
from contextlib import contextmanager, suppress
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.localization import theme_content, theme_store, theme_units
from commera.localization.content import translate
from commera.localization.languages import StorefrontLanguages
from commera.localization.translation_items import get_overview
from commera.search.translations import get_translated_titles
from commera.shop_themes.doctype.shop_theme.shop_theme import get_theme_context
from commera.storefront.shop_data import translate_categories
from commera.tests.stand_ins import stand_in
from commera.tests.test_theme_content import FakeTheme

THEME = "Commera Standard"
TITLE = "_Test Collection Été"


class FakeShopTheme(FakeTheme):
	"""`neoffice_theme.localized` with the reads of one whole document."""

	def __init__(self, language="de", rows=None, documents=None):
		super().__init__(language, rows)
		self.documents = documents or {}

	def get_document_translations(self, ref_doctype, ref_name, language=None):
		return {
			(row_name, fieldname): text
			for (doctype, name, row_name, fieldname), text in self.documents.items()
			if doctype == ref_doctype and name == ref_name
		}


class FakeShopStore:
	"""Stands in for `neoffice_theme.translation.shop`; `stored` is {(doctype, name, row, field): text}."""

	def __init__(self, stored=None):
		self.stored = stored or {}
		self.saved = []

	def languages(self):
		return [{"code": "de", "published": True}]

	def rows(self, ref_doctype, ref_names, language):
		return {
			(name, row_name, fieldname): {"text": text, "status": "Machine", "origin": "Machine"}
			for (doctype, name, row_name, fieldname), text in self.stored.items()
			if doctype == ref_doctype and name in ref_names
		}

	def save(self, ref_doctype, ref_name, fieldname, language, text, row_name="", source=None):
		self.saved.append((ref_doctype, ref_name, fieldname, language, text, row_name))


@contextmanager
def theme_installed(theme=None, store=None):
	# a developer site reads each app's hooks anew: the real ones stay importable under the stand-in
	with suppress(ImportError):
		importlib.import_module("neoffice_theme.hooks")
	package = types.ModuleType("neoffice_theme")
	package.__file__ = __file__  # frappe._ reads an installed app's folder while the stand-in is in place
	translation = types.ModuleType("neoffice_theme.translation")
	package.localized = theme or FakeShopTheme(language=None)
	package.translation = translation
	translation.shop = store or FakeShopStore()
	modules = {
		"neoffice_theme": package,
		"neoffice_theme.localized": package.localized,
		"neoffice_theme.translation": translation,
		"neoffice_theme.translation.shop": translation.shop,
	}
	# Frappe keeps the hooks for one request, and a test run is one long request: read them again
	frappe.local.request_cache.clear()
	try:
		with stand_in(modules):
			yield package
	finally:
		frappe.local.request_cache.clear()


class TestTheShopsOwnTextsInTheThemesStore(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		# A site sees Commera's hooks (translatable resources) only once it is switched on.
		switch = patch.dict(frappe.local.conf, {"commera_active": 1})
		switch.start()
		self.addCleanup(switch.stop)
		self.addCleanup(frappe.local.cache.pop, theme_content.FAILED_FLAG, None)
		collection = frappe.get_doc({"doctype": "Commera Collection", "title": TITLE, "enabled": 1})
		collection.db_insert()
		self.collection = collection.name
		self.addCleanup(frappe.db.delete, "Commera Collection", {"name": self.collection})

	def rows(self):
		return {("Commera Collection", self.collection, "title"): "Sommer"}

	def test_a_collection_title_is_read_in_the_theme_language(self):
		card = [{"name": self.collection, "label": TITLE}]
		with theme_installed(FakeShopTheme(rows=self.rows())):
			self.assertEqual(translate_categories(card)[0]["label"], "Sommer")
		with theme_installed(FakeShopTheme(language=None, rows=self.rows())):
			self.assertEqual(translate_categories(card)[0]["label"], TITLE)

	def test_the_shop_name_is_read_in_the_theme_language(self):
		record = [{"name": "Commera Settings", "store_name": "Boutique d'essai"}]
		rows = {("Commera Settings", "Commera Settings", "store_name"): "Testladen"}
		with theme_installed(FakeShopTheme(rows=rows)):
			shown = translate(record, ["store_name"], doctype="Commera Settings")
		self.assertEqual(shown[0]["store_name"].value, "Testladen")

	def test_section_texts_are_shown_in_the_theme_language_and_the_layout_is_left_alone(self):
		context = get_theme_context(THEME)
		layout = {"sections": [{"id": "hero", "type": "hero", "settings": {"heading": "Des vêtements"}}]}
		documents = {("Shop Theme", THEME, "index/hero", "heading"): "Kleider zum Leben"}
		with theme_installed(FakeShopTheme(documents=documents)):
			shown = theme_units.localize_layout(context, "index", layout)
		self.assertEqual(shown["sections"][0]["settings"]["heading"]["de"], "Kleider zum Leben")
		self.assertEqual(layout["sections"][0]["settings"]["heading"], "Des vêtements")
		with theme_installed(FakeShopTheme(language=None, documents=documents)):
			self.assertIs(theme_units.localize_layout(context, "index", layout), layout)

	def test_the_theme_lists_its_section_texts(self):
		units = theme_units.units_of(THEME)
		found = {(unit["row_name"], unit["fieldname"]) for unit in units}
		self.assertIn(("index/hero", "heading"), found)
		# an address is not a text, and an empty one is nothing to translate
		self.assertNotIn(("index/hero", "primary_url"), found)
		self.assertTrue(all(unit["text"] and unit["role"] for unit in units))

	def test_the_search_index_holds_the_titles_of_the_theme(self):
		records = [frappe._dict(name=self.collection, title=TITLE)]
		store = FakeShopStore({("Commera Collection", self.collection, "", "title"): "Sommer"})
		with theme_installed(FakeShopTheme(language=None, rows=self.rows()), store):
			titles = get_translated_titles("Commera Collection", records)
		self.assertEqual(titles[self.collection]["de"], "Sommer")

	def test_the_dashboard_lists_and_writes_the_themes_translations(self):
		store = FakeShopStore({("Commera Collection", self.collection, "", "title"): "Sommer"})
		with theme_installed(store=store):
			self.assertIn("de", [language.code for language in theme_store.get_languages().configured])
			types_shown = [resource.type for resource in theme_store.get_resources()]
			resource = theme_store.get_resource("collection")
			page = resource.list_entries("de", filters={"name": self.collection})
			resource.write(self.collection, "title", "de", "Sommerzeit")
		self.assertIn("collection", types_shown)
		# pages and menus are not in the theme's store: showing them here would write what no one reads
		self.assertNotIn("menu", types_shown)
		self.assertEqual(
			[(e.field, e.value, e.status) for e in page.entries], [("title", "Sommer", "current")]
		)
		self.assertEqual(
			store.saved, [("Commera Collection", self.collection, "title", "de", "Sommerzeit", "")]
		)

	def test_only_who_may_set_the_languages_is_offered_to_add_one(self):
		allowed = frappe.has_permission
		for may in (True, False):

			def has_permission(doctype=None, *args, may=may, **kwargs):
				return may if doctype == "Translation Settings" else allowed(doctype, *args, **kwargs)

			with (
				theme_installed(store=FakeShopStore()),
				patch.object(frappe, "has_permission", has_permission),
			):
				self.assertEqual(get_overview()["can_add_language"], may)

	def test_a_shop_with_a_language_the_theme_does_not_have_keeps_its_own_screen(self):
		own = StorefrontLanguages("fr", [("ar", True)])
		with (
			theme_installed(store=FakeShopStore()),
			patch.object(StorefrontLanguages, "load", return_value=own),
		):
			self.assertFalse(theme_store.is_active())
			self.assertIn("ar", [language.code for language in theme_store.get_languages().configured])
		with (
			theme_installed(store=FakeShopStore()),
			patch.object(StorefrontLanguages, "load", return_value=StorefrontLanguages("fr", [("de", True)])),
		):
			self.assertTrue(theme_store.is_active())

	def test_a_translation_written_in_the_theme_refreshes_the_shop(self):
		row = SimpleNamespace(ref_doctype="Commera Collection", ref_name=self.collection, fieldname="title")
		with (
			patch("commera.search.sync.enqueue_upsert") as upsert,
			patch("commera.storefront.cache.bump_catalog_and_shop") as bump,
		):
			theme_store.translation_changed(row)
		upsert.assert_called_once_with("Commera Collection", self.collection)
		bump.assert_called_once()

		# a product page shows the item's description where it has no long text
		with patch("commera.storefront.cache.bump_catalog") as bump:
			theme_store.translation_changed(
				SimpleNamespace(ref_doctype="Item", ref_name="X", fieldname="description")
			)
		bump.assert_called_once()
