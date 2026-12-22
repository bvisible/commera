# //// Neoffice — added file (no upstream equivalent)
"""A merchant's ranking leads the default order of a text search, as it does in the list without one. The index
gives the order of relevance (set here); what the test reads is what the engine does with the ranking."""

from unittest.mock import patch

import frappe

from commera.search.sqlite_product_search import SqliteProductSearch
from commera.tests.test_promotion import PRODUCT, PromotionCase
from commera.webshop_catalog import ranking
from commera.webshop_catalog.fields import install_fields


class TestSearchRanking(PromotionCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# A field is a change of the table: it is made before any test has a savepoint to keep.
		install_fields("ranking")

	def setUp(self):
		super().setUp()
		self.engine = SqliteProductSearch()
		self.third = f"ZZ Third {self.suffix}"
		self.relevance = [self.variant.name, self.second.name, self.third]
		rows = [{"name": name} for name in self.relevance]
		for method, value in {"fts_query_for": "term", "narrow_clause": ("", []), "sql": rows}.items():
			patcher = patch.object(self.engine, method, return_value=value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def rank(self, page, value):
		frappe.db.set_value(PRODUCT, page, ranking.FIELD, value)

	def get_names(self, **arguments):
		return self.engine.search_products({"search": "term"}, page_length=50, **arguments)

	def test_without_a_ranking_the_order_is_the_relevance(self):
		with patch.object(ranking, "is_in_use", return_value=False):
			self.assertEqual(self.get_names(), self.relevance)

	def test_a_ranked_page_comes_first(self):
		self.rank(self.second.name, 5)

		self.assertEqual(self.get_names(), [self.second.name, self.variant.name, self.third])

	def test_the_higher_ranking_comes_first_and_the_unranked_keep_their_relevance(self):
		self.rank(self.variant.name, 2)
		self.rank(self.second.name, 9)

		self.assertEqual(self.get_names(), [self.second.name, self.variant.name, self.third])

	def test_the_pages_of_a_ranked_search_do_not_overlap(self):
		self.rank(self.variant.name, 3)
		self.rank(self.second.name, 9)

		first = self.engine.search_products({"search": "term"}, page=1, page_length=1)
		second = self.engine.search_products({"search": "term"}, page=2, page_length=1)
		last = self.engine.search_products({"search": "term"}, page=3, page_length=1)

		self.assertEqual((first, second, last), ([self.second.name], [self.variant.name], [self.third]))

	def test_a_chosen_sort_ignores_the_ranking(self):
		self.rank(self.second.name, 9)

		self.assertEqual(self.get_names(sort_by="price_low"), self.relevance)

	def test_the_ranks_are_read_for_the_pages_asked(self):
		self.rank(self.second.name, 4)

		self.assertEqual(
			ranking.get_ranks([self.variant.name, self.second.name, self.third]), {self.second.name: 4}
		)
		self.assertEqual(ranking.get_ranks([]), {})
