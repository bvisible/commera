# //// Neoffice — added file (no upstream equivalent): the words of the search index, in every way they are written.
"""What sqlite_product_search.py asks beside upstream's: its index holds « Rösti » as « roesti » and « rosti » too, and a word is
asked in the ways it may be typed (search/spellings.py). Without the theme every answer is upstream's."""

import sqlite3

from frappe.search.sqlite_search import TITLE_EXACT_MATCH_BOOST

from commera.search import spellings


def add_other_ways(indexed: str, title: str | None, content: str) -> str:
	"""The text the index holds, with the other ways its words may be typed: the tokenizer reads no letter that stands for two."""
	return f"{indexed} {spellings.as_typed(f'{title or str()} {content}')}".strip()


class EverySpelling:
	"""Between upstream's engine and Frappe's own: upstream's methods keep the first word."""

	def _prepare_fts_query(self, query):
		"""A word typed with one letter for two (« rösti ») is asked with the two and with the one."""
		asked = super()._prepare_fts_query
		ways = [spellings.ways(word) for word in query.split()]
		if all(len(said) == 1 for said in ways):
			return asked(query)
		# FTS5 rejects an implicit AND next to a bracketed group, so AND is explicit.
		return " AND ".join(
			f"({' OR '.join(asked(way) for way in said)})" if len(said) > 1 else asked(said[0])
			for said in ways
		)

	def _get_title_boost(self, row, query, query_words):
		"""Frappe compares the letters: a product named « Crème » was ranked behind those that only mention « creme »."""
		if spellings.rule() and spellings.finder(query)(row["original_title"]):
			return TITLE_EXACT_MATCH_BOOST
		return super()._get_title_boost(row, query, query_words)

	def finds(self, word):
		"""Whether a word finds something: then it is no mistake. The vocabulary holds whole words with their accents, and
		« creme » was corrected into the « crema » of the same shop, whose « Crème » was not shown."""
		asked = "SELECT 1 FROM search_fts WHERE search_fts MATCH ? LIMIT 1"
		try:
			return bool(self.sql(asked, (self._prepare_fts_query(word),), read_only=True))
		except sqlite3.Error:
			return False
