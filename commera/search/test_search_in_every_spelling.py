# //// Neoffice — added file (no upstream equivalent): a word is found in every way it is written.
"""« Rösti » is found by « roesti », « Müller » by « mueller », and « creme » is « Crème », no mistake for another word: the index and
the list read in the database say the same, and a shop without the theme searches as before (asked on 25.12.2026)."""

import copy
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.catalog import grid as utils
from commera.search import spellings, sqlite_product_search
from commera.search.catalogue_fixtures import SearchCatalogue
from commera.search.engine_cache import clear_search_engine, get_search_engine
from commera.search.spelling_fixtures import WAYS, EverySpelling
from commera.search.sqlite_product_search import SqliteProductSearch
from commera.search.typeahead import get_typeahead

TEST_INDEX_NAME = "test_commera_spelling_search.db"
PRODUCT = "Style Attribute Variant"


class TestSearchInEverySpelling(EverySpelling, SearchCatalogue, IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.original_index_name = SqliteProductSearch.INDEX_NAME
		cls.original_indexable = SqliteProductSearch.INDEXABLE_DOCTYPES
		SqliteProductSearch.INDEX_NAME = TEST_INDEX_NAME

		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.default_price_list
		cls.sale_price_list = settings.sale_price_list
		cls.price_names = {}

		cls.drop_catalogue()
		cls.build_catalogue()
		cls.umlaut = cls.named("Zzrösti maison")
		cls.ligature = cls.named("Zzrœsti fromage")
		cls.miller = cls.named("Zzmüller Zzbœuf")
		cls.cream = cls.named("Zzcrème")
		cls.crema = cls.named("Zzcrema")
		# it says the word, and is not named so
		cls.plate = cls.named("Zzplat du jour", color="Zzrösti")
		scoped = copy.deepcopy(cls.original_indexable)
		scoped[PRODUCT]["filters"] = {
			"is_published": 1,
			"name": (
				"in",
				[cls.umlaut, cls.ligature, cls.miller, cls.cream, cls.crema, cls.plate, cls.red],
			),
		}
		SqliteProductSearch.INDEXABLE_DOCTYPES = scoped
		# Fixtures outlive one test method, so they are committed and torn down explicitly.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	@classmethod
	def tearDownClass(cls):
		cls.drop_catalogue()
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		SqliteProductSearch().drop_index()
		SqliteProductSearch.INDEX_NAME = cls.original_index_name
		SqliteProductSearch.INDEXABLE_DOCTYPES = cls.original_indexable
		super().tearDownClass()

	@classmethod
	def named(cls, name, color=None):
		"""A product with this name, of the red model, in one size."""
		code = f"ZZ-{frappe.scrub(name).upper()[:20]}"
		return cls.make_variant(
			cls.configurator, color=color or name, display_name=name, sizes=[("8", code, 10, None)]
		)

	def setUp(self):
		super().setUp()
		self.build()

	def build(self):
		clear_search_engine()
		self.addCleanup(clear_search_engine)
		engine = SqliteProductSearch()
		engine.drop_index()
		engine.build_index()

	def suggested(self, typed):
		"""What is shown under the search field, and the word it was corrected into."""
		frappe.local.request_cache.clear()
		answer = get_typeahead(typed, limit=20)
		return [card["name"] for card in answer["products"]], answer["corrected_query"]

	def listed(self, typed):
		"""What the page of the results shows, with its total."""
		frappe.local.request_cache.clear()
		cards = utils.get_product_list(filters={"search": typed})
		self.assertEqual(utils.get_total_product_count(filters={"search": typed}), len(cards), typed)
		return {card["name"] for card in cards}

	@property
	def spellings(self):
		"""What is typed, and the products it finds."""
		both = {self.umlaut, self.ligature, self.plate}
		return {
			"zzroesti": both,
			"zzrosti": both,
			"zzrösti": both,
			"Zzrœsti": both,
			"ZZROE": both,
			"zzmueller": {self.miller},
			"zzmuller": {self.miller},
			"zzmüller": {self.miller},
			"zzboeuf": {self.miller},
			"zzbœuf zzmueller": {self.miller},
			"zzrœsti fromage": {self.ligature},
			"zzroesti zzmueller": set(),
		}

	# -- the index ---------------------------------------------------------------------------------------

	def test_the_index_finds_a_word_in_every_spelling(self):
		for typed, products in self.spellings.items():
			with self.subTest(typed):
				names, corrected = self.suggested(typed)
				self.assertEqual(set(names), products)
				self.assertIsNone(corrected if products else None, "a right word is no mistake")
				self.assertEqual(self.listed(typed), products)

	def test_a_word_typed_without_its_accent_is_no_other_word(self):
		"""« creme » was read as a mistake for the « crema » of the same shop, and the creams were not shown."""
		self.assertEqual(self.suggested("zzcreme"), ([self.cream], None))
		self.assertEqual(self.listed("zzcreme"), {self.cream})
		self.assertEqual(self.suggested("zzcrema"), ([self.crema], None))

	def test_a_product_named_so_comes_before_one_that_only_says_it(self):
		for typed in ("zzroesti", "zzrosti", "zzrœsti", "zzrösti"):
			with self.subTest(typed):
				names, _corrected = self.suggested(typed)
				self.assertEqual(names[-1], self.plate)

	def test_a_product_saved_during_the_day_is_found_the_same_way(self):
		"""The words the correction knows are read once a night: a new name is no mistake until then."""
		new = self.named("Zzgnöcchi")
		self.addCleanup(frappe.delete_doc, PRODUCT, new, force=True, ignore_permissions=True)
		scoped = copy.deepcopy(SqliteProductSearch.INDEXABLE_DOCTYPES)
		scoped[PRODUCT]["filters"]["name"][1].append(new)
		with (
			patch.object(SqliteProductSearch, "INDEXABLE_DOCTYPES", scoped),
			patch.dict(WAYS, {"zzgnöcchi": ("zzgnoecchi", "zzgnocchi")}),
		):
			clear_search_engine()
			get_search_engine().index_docs(PRODUCT, [new])
			for typed in ("zzgnocchi", "zzgnoecchi", "zzgnöcchi"):
				with self.subTest(typed):
					self.assertEqual(self.suggested(typed), ([new], None))

	def test_a_list_read_already_is_narrowed_by_every_word_with_the_theme_or_without(self):
		for rule in (spellings.rule(), None):
			with self.subTest(theme=bool(rule)), patch.object(spellings, "rule", return_value=rule):
				self.assertTrue(spellings.finder("chairs furniture")("Furniture", "Chairs"))
				self.assertFalse(spellings.finder("furniture lamps")("Furniture", "Chairs"))
				self.assertTrue(spellings.finder("  ")("Furniture", None))

	def test_the_merchant_s_page_is_told_where_the_rule_is(self):
		address = "/assets/neoffice_theme/js/spellings.js?v=1"
		for rule, told in ((None, ""), (SimpleNamespace(page_script=lambda: address), address)):
			with self.subTest(told=told), patch.object(spellings, "rule", return_value=rule):
				self.assertEqual(spellings.page_script(), told)

	def test_a_mistyped_word_is_still_corrected(self):
		self.assertEqual(self.suggested("zzwidgte"), ([self.red], "zzwidget"))

	# -- the list read in the database --------------------------------------------------------------------

	def test_the_list_read_in_the_database_says_the_same(self):
		"""What a filter only the database knows, a buyer's own prices or a few letters ask for."""
		with patch("commera.search.query.use_qb_fallback", return_value=True):
			for typed, products in self.spellings.items():
				with self.subTest(typed):
					self.assertEqual(self.listed(typed) - {self.red, self.blue, self.green}, products)

	def test_a_few_letters_are_enough(self):
		self.assertLessEqual({self.umlaut, self.ligature}, self.listed("zro"))
		self.assertLessEqual({self.umlaut, self.ligature}, self.listed("roe"))

	def test_a_translated_name_is_found_in_every_spelling(self):
		from commera.search.test_search_languages import register

		self.publish_languages("en", "fr")
		name = register(PRODUCT, self.red, "display_name", "fr", "Zzmüller rouge")
		self.addCleanup(frappe.db.delete, "Commera Content Translation", name)
		with patch("commera.search.query.use_qb_fallback", return_value=True):
			self.assertEqual(self.listed("zzmueller"), {self.red, self.miller})

	# -- a shop without the theme -----------------------------------------------------------------------

	def test_without_the_theme_the_shop_searches_as_before(self):
		with patch.object(spellings, "rule", return_value=None):
			self.build()
			self.assertEqual(sqlite_product_search.searchable_content("Zzrösti", "maison"), "maison")
			self.assertEqual(self.listed("zzrosti"), {self.umlaut, self.plate})
			self.assertEqual(self.listed("zzroesti fromage"), set())
			engine = SqliteProductSearch()
			self.assertEqual(engine._prepare_fts_query("Zzrösti 12"), '"Zzrösti"* "12"')
