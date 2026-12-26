# //// Neoffice — added file (no upstream equivalent): the search index, read for the shop of this request.
"""The index holds the whole catalogue, and every word of it to correct a mistyped one. What a shop does not show is left out of
each read, and a word is only corrected into one the shop shows: « Showing results for » names nothing kept elsewhere."""

import re
import sqlite3

import frappe

from commera import shop
from commera.storefront_cache import get_epoch_cached
from commera.webshop_catalog import category_pages, closed_categories, sold_units

# How many of Frappe's look-alikes are read until one is shown here.
LOOK_ALIKES = 50


class ShownHere:
	"""Under index_spellings.py, over Frappe's own engine: upstream's methods keep the first word."""

	def leave_out(self, clauses, params, prefix=""):
		"""Add to a read of the index what keeps the records this shop does not show out of it."""
		sold_units.leave_out_of_index(clauses, params, prefix)
		if records := get_left_out()["records"]:
			clauses.append(f" AND {prefix}doc_id NOT IN (SELECT value FROM json_each(?))")
			params.append(records)

	def reaches(self, match):
		"""Whether the FTS5 query `match` finds a record this shop shows."""
		clauses, params = [], [match]
		self.leave_out(clauses, params)
		asked = f"SELECT 1 FROM search_fts WHERE search_fts MATCH ?{''.join(clauses)} LIMIT 1"
		try:
			return bool(self.sql(asked, params, read_only=True))
		except sqlite3.Error:
			return False

	def shows(self, word):
		"""Whether this shop shows a record that holds the whole `word`. A product also holds the name of its category: that of a
		closed one counts only where a title says it too."""
		column = "title : " if word in get_left_out()["words"] else ""
		return self.reaches(f'{column}"{word}"')

	def _find_similar_words(self, word):
		"""The nearest of Frappe's look-alikes that this shop shows."""
		alike = super()._find_similar_words(word, max_suggestions=LOOK_ALIKES)
		shown = next(filter(self.shows, alike), None)
		return [shown] if shown else []

	def keep_shown(self, word, candidates):
		"""Those of upstream's `candidates` near enough to `word` to be chosen, and shown here."""
		from commera.search.sqlite_product_search import MAX_EDIT_DISTANCE_FALLBACK, levenshtein_distance

		return [
			row
			for row in candidates
			if levenshtein_distance(word, row["word"]) <= MAX_EDIT_DISTANCE_FALLBACK
			and self.shows(row["word"])
		]


def get_left_out() -> dict:
	"""{"records": those of the index this request's shop does not show, as JSON, or "", "words": of its closed categories}."""
	return get_epoch_cached("left_out_of_search", shop.get_cache_suffix(), ("catalog", "shop"), find_left_out)


def find_left_out() -> dict:
	closed = closed_categories.get_closed_collections()
	names = category_pages.get_hidden_groups()
	if closed:
		filters = {"name": ("in", list(closed))}
		names.update(frappe.get_all(category_pages.COLLECTION, filters=filters, pluck="title"))
	records = [f"{shop.PAGE}:{name}" for name in shop.get_unsold_pages()]
	records += [f"{category_pages.COLLECTION}:{name}" for name in closed]
	return {
		# One JSON parameter: SQLite caps how many a query takes.
		"records": frappe.as_json(records) if records else "",
		"words": sorted({word for name in names for word in re.findall(r"\w+", (name or "").lower())}),
	}
