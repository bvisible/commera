# //// Neoffice — added file (no upstream equivalent): a translation is found in every way it is written.
"""Upstream's own question to the database, whose columns say a text as search/spellings.py does."""

from copy import copy

from commera.localization import translation_queries as upstream
from commera.search.spellings import holds


class Spelled:
	"""A column, as far as a search asks it."""

	def __init__(self, column):
		self.column = column

	def like(self, needle):
		return holds(self.column, needle)


class RecordQuery(upstream.RecordQuery):
	def search(self, text, limit):
		spelled = copy(self)
		spelled.sources = [Spelled(column) for column in self.sources]
		spelled.translations = [Spelled(column) for column in self.translations]
		return super(RecordQuery, spelled).search(text, limit)
