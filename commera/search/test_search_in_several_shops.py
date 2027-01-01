# //// Neoffice — added file (no upstream equivalent): the search of a shop that does not sell the whole catalogue.
"""As soon as one product was reserved for a shop, no search suggested a category nor corrected a mistyped word. Both work,
and no buyer reads the name of a category or a product another shop keeps, or of a category switched off (26.12.2026)."""

import copy
from unittest.mock import patch

import frappe

from commera.catalog import grid as utils
from commera.search import engine_limits
from commera.search import query as search_query
from commera.search.engine_cache import clear_search_engine
from commera.search.sqlite_product_search import SqliteProductSearch
from commera.search.typeahead import get_typeahead
from commera.tests.shop_support import TRADE_SHOP, use_shop
from commera.tests.test_multi_shop_catalogue import ELSEWHERE, MAIN, PAGE, list_for
from commera.tests.test_shop_category_tree import SwitchCase

COLLECTION = "Commera Collection"
NOTHING = (set(), set(), None)


class TestSearchInSeveralShops(SwitchCase):
	"""A lantern in the category « Tents », sold in every shop. A compass in « Chairs » and in the selection « Zztrappeur »."""

	def setUp(self):
		super().setUp()
		self.lantern, self.compass = self.tents_page, self.chairs_page
		self.tents_collection = frappe.db.get_value(COLLECTION, {"title": self.tents}, "name")
		names = {self.lantern: "Zzlanterne Zzcabana", self.compass: "Zzboussole Zzcabane Zzcabane"}
		for page, group in ((self.lantern, self.tents), (self.compass, self.chairs)):
			frappe.db.set_value(PAGE, page, {"display_name": names[page], "item_group": group})
		self.selection = self.make_collection("Zztrappeur", self.compass).name
		self.build_own_index()

	def build_own_index(self):
		scoped = copy.deepcopy(SqliteProductSearch.INDEXABLE_DOCTYPES)
		scoped[PAGE]["filters"] = {"is_published": 1, "name": ("in", [self.lantern, self.compass])}
		collections = [self.tents_collection, self.chairs_collection, self.selection]
		scoped[COLLECTION]["filters"] = {"enabled": 1, "name": ("in", collections)}
		own = {"INDEX_NAME": "test_several_shops_search.db", "INDEXABLE_DOCTYPES": scoped}
		self.enterContext(patch.multiple(SqliteProductSearch, **own))
		clear_search_engine()
		self.addCleanup(clear_search_engine)
		SqliteProductSearch().drop_index()
		self.addCleanup(SqliteProductSearch().drop_index)
		SqliteProductSearch().build_index()

	def forget_the_request(self):
		clear_search_engine()
		frappe.local.request_cache.clear()
		frappe.local.commera_storefront_menu = None

	def suggested(self, typed):
		"""(the products, the categories, the word it was corrected into) under the search field."""
		self.forget_the_request()
		answer = get_typeahead(typed, limit=20)
		products = {card["name"] for card in answer["products"]}
		return products, {link["name"] for link in answer["categories"]}, answer["corrected_query"]

	def listed(self, typed):
		"""What the page of the results shows; its total and its filters count the same products."""
		self.forget_the_request()
		filters = {"search": typed}
		names = {card["name"] for card in utils.get_product_list(filters=filters)}
		self.assertEqual(utils.get_total_product_count(filters=filters), len(names), typed)
		self.assertFalse(search_query.use_qb_fallback(filters), "the index answers")
		counted = search_query.listing_facet_counts(filters)
		colours = {frappe.db.get_value(PAGE, name, "attribute_value") for name in names}
		self.assertEqual(set(counted["colors"]), colours, typed)
		return names

	def in_both_shops(self):
		"""The main shop and another one: neither sells what is reserved for a third."""
		for shop, is_default in ((MAIN, 1), (TRADE_SHOP, 0)):
			use_shop(self, shop, is_default=is_default)
			yield shop

	def test_a_category_is_suggested_though_a_product_is_reserved(self):
		list_for(self.compass, ELSEWHERE)

		for shop in self.in_both_shops():
			self.assertEqual(self.suggested("tents"), ({self.lantern}, {self.tents_collection}, None), shop)
			self.assertEqual(self.suggested("tentz")[1:], ({self.tents_collection}, "tents"), shop)

	def test_a_mistyped_word_is_corrected_though_a_product_is_reserved(self):
		list_for(self.compass, ELSEWHERE)

		for shop in self.in_both_shops():
			self.assertEqual(self.suggested("zzlantrene"), ({self.lantern}, set(), "zzlanterne"), shop)
			self.assertEqual(self.listed("zzlantrene"), {self.lantern}, shop)

	def test_what_another_shop_keeps_is_neither_found_nor_named(self):
		"""The product by its name, whole, begun or mistyped, and the categories that hold nothing else."""
		list_for(self.compass, ELSEWHERE)

		for shop in self.in_both_shops():
			for typed in (
				"zzboussole",
				"zzbouss",
				"zzbousole",
				"chairs",
				"chairz",
				"zztrappeur",
				"zztrapeur",
			):
				self.assertEqual(self.suggested(typed), NOTHING, (shop, typed))
				self.assertEqual(self.listed(typed), set(), (shop, typed))

	def test_the_nearest_word_shown_here_is_proposed_not_the_one_kept_elsewhere(self):
		self.assertEqual(self.suggested("zzcabanu")[2], "zzcabane")
		list_for(self.compass, ELSEWHERE)

		for shop in self.in_both_shops():
			for typed in ("zzcabanu", "zzcabane"):
				self.assertEqual(self.suggested(typed), ({self.lantern}, set(), "zzcabana"), (shop, typed))

	def test_the_shop_that_keeps_it_finds_all_of_it(self):
		list_for(self.compass, ELSEWHERE)
		use_shop(self, ELSEWHERE)

		self.assertEqual(self.suggested("zzbousole"), ({self.compass}, set(), "zzboussole"))
		self.assertEqual(self.listed("zzbousole"), {self.compass})
		self.assertEqual(self.suggested("chairs"), ({self.compass}, {self.chairs_collection}, None))
		self.assertEqual(self.suggested("zztrapeur"), (set(), {self.selection}, "zztrappeur"))

	def test_a_shop_that_sells_only_its_own_names_nothing_else(self):
		list_for(self.compass, TRADE_SHOP)
		use_shop(self, TRADE_SHOP, custom_only_listed_products=1)

		self.assertEqual(self.suggested("zzbousole"), ({self.compass}, set(), "zzboussole"))
		for typed in ("zzlanterne", "zzlantrene", "tents", "tentz"):
			self.assertEqual(self.suggested(typed), NOTHING, typed)

	def test_a_category_switched_off_is_neither_suggested_nor_named(self):
		"""Its products stay on sale: they are found by the word, which is not proposed to who types another."""
		self.assertEqual(self.suggested("chairz")[1:], ({self.chairs_collection}, "chairs"))

		self.switch(self.chairs, show_in_website=0)

		self.assertEqual(self.suggested("chairs")[1:], (set(), None))
		self.assertEqual(self.suggested("chairz"), NOTHING)
		self.assertEqual(self.suggested("zzbousole"), ({self.compass}, set(), "zzboussole"))

	def test_what_the_index_does_not_hold_is_still_read_in_the_database(self):
		list_for(self.compass, ELSEWHERE)
		use_shop(self, TRADE_SHOP)
		self.assertTrue(engine_limits.index_knows("zzlanterne"))

		with patch.object(engine_limits, "get_search_engine", return_value=object()):
			self.assertFalse(
				engine_limits.index_knows("zzlanterne"), "an engine that cannot leave a page out"
			)
		use_shop(self, TRADE_SHOP, price_list=self.default_price_list)
		self.assertFalse(engine_limits.index_knows("zzlanterne"), "a shop with prices of its own")
