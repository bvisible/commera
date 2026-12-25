# //// Neoffice — added file (no upstream equivalent): a word is found in every way it is written.
"""The shop's one door to the rule of the Neoffice theme (neoffice_theme/spellings.py), which every search of an instance asks:
« Rœsti » is found by « roesti », « rosti » and « roe ». Without the theme, each function answers what the shop did before."""

import re
from collections import Counter
from functools import cache, lru_cache

import frappe
from frappe.query_builder import Criterion
from frappe.utils import cstr

# A page of a list is filled by a word or two
WORDS_ASKED = 8


@cache
def rule():
	"""The theme's rule; None on a site without the theme, or with one older than this file."""
	try:
		from neoffice_theme import spellings
	except ImportError:
		return None
	return spellings if hasattr(spellings, "as_typed") else None


def as_typed(text: str) -> str:
	"""The other ways the words of a text may be typed, for the index to hold."""
	return found.as_typed(text) if (found := rule()) else ""


def written(doctype: str, text: str | None, fields) -> list[str]:
	"""The words themselves, as the records of a doctype write them in these fields another way than a text is typed: « rösti » and
	« rœsti » for « roesti », the most frequent first. A list that compares letters is asked again with them."""
	text = " ".join(cstr(text).split())
	names = found.other_records(doctype, text, fields) if text and (found := rule()) else []
	if not names:
		return []
	said = re.compile(found.pattern_of(text) + r"\w*", re.IGNORECASE)
	rows = frappe.get_all(doctype, filters={"name": ("in", names)}, fields=list(fields))
	words = Counter(
		word.group().lower() for row in rows for value in row.values() if (word := said.search(cstr(value)))
	)
	return [word for word, _times in words.most_common(WORDS_ASKED)]


def ways(word: str) -> list[str]:
	"""How the index is asked for a word: as it is typed, or both with the two letters and with the one where it is typed with one
	letter that stands for two (« rösti » is « roesti » and « rosti »)."""
	said = sorted(found.written_out(word)) if (found := rule()) else []
	return said if len(said) > 1 else [word]


def finder(search: str | None):
	"""Whether texts hold every word of a search between them, asked of each row of a list that is read already."""
	return _finder(rule(), cstr(search))


@lru_cache(maxsize=64)  # a list asks it again for each of its rows
def _finder(found, search):
	if found:
		return found.finder(search)
	words = search.casefold().split()

	def held_by(*texts):
		text = " ".join(cstr(each) for each in texts).casefold()
		return all(word in text for word in words)

	return held_by


def page_script() -> str:
	"""The address of the rule for a page that narrows its own list (dashboard/src/data/spelling.js); empty without the theme."""
	return ((found := rule()) and found.page_script()) or ""


def holds(column, text: str):
	"""The criterion of a column that says a text, in every way it may be written there. Upstream's own `%text%` is the text."""
	text = text[1:-1] if len(text) > 1 and text[0] == text[-1] == "%" else text
	typed = column.like(f"%{text}%")
	asked = found.in_column("", text)[1] if (found := rule()) else ()
	if len(asked) < 3:
		return typed
	_typed, outline, pattern = asked
	return typed | (column.like(outline) & column.regexp(pattern))


def says(text: str, *columns):
	"""The criterion of a text said in any of these columns."""
	return Criterion.any(holds(column, text) for column in columns)


def anywhere(doctype: str, text: str, fields) -> list:
	"""The or_filters of a text to be found in any of these fields of a doctype."""
	if found := rule():
		return found.anywhere(doctype, text, fields)
	return [[doctype, field, "like", f"%{text}%"] for field in fields]
