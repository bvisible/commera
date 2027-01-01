# //// Neoffice — added file (no upstream equivalent): the rule of the spellings, for the tests of a site without the Neoffice theme.
"""The rule itself is the theme's and is held to its own examples there. Where it is not installed (the CI of this app), a stand-in
that knows the few words of the tests answers in its place, so that what the shop asks and writes is tested all the same."""

import re
from unittest.mock import patch

import frappe

from commera.platform.roles import COMMERA_ADMIN
from commera.search import spellings

# who runs the shop, and no more
OWNER = "essais+ci-commera-owner@neoemail.ch"
BUYER = "essais+ci-commera-buyer@neoemail.ch"
# a word: the ways it may be typed, without an accent
WAYS = {
	"zzrösti": ("zzroesti", "zzrosti"),
	"zzrœsti": ("zzroesti", "zzrosti"),
	"zzmüller": ("zzmueller", "zzmuller"),
	"zzbœuf": ("zzboeuf",),
	"zzcrème": ("zzcreme",),
}
PLAIN = str.maketrans({"è": "e", "ö": "o", "ü": "u"})


class Rule:
	"""Enough of neoffice_theme/spellings.py for the words above."""

	@classmethod
	def as_typed(cls, text):
		return " ".join(
			dict.fromkeys(way for word in (text or "").lower().split() for way in WAYS.get(word, ()))
		)

	@classmethod
	def written_out(cls, word):
		word = word.lower()
		return set(WAYS.get(word, (word.translate(PLAIN),)))

	@classmethod
	def finder(cls, search):
		words = [cls.written_out(word) for word in (search or "").split()]

		def found(*texts):
			told = " ".join(f"{text} {cls.as_typed(text)}" for text in texts if text).lower()
			told = f"{told} {told.translate(PLAIN)}"
			return all(any(way in told for way in ways) for ways in words)

		return found

	@classmethod
	def written_as(cls, text):
		"""The words of the table that `text` is one of the ways to type, or a part of one."""
		return [
			word
			for word, ways in WAYS.items()
			if any(o in way for o in cls.written_out(text) for way in ways)
		]

	@classmethod
	def in_column(cls, column, text):
		words = cls.written_as(text)
		if not words:
			return f"{column} LIKE %s", [f"%{text}%"]
		return f"({column} LIKE %s OR ({column} LIKE %s AND {column} REGEXP %s))", [
			f"%{text}%",
			"%",
			"|".join(words),
		]

	@classmethod
	def pattern_of(cls, text):
		return f"(?:{'|'.join(map(re.escape, cls.written_as(text)))})"

	@classmethod
	def other_records(cls, doctype, text, fields):
		words = cls.written_as(text)
		return words and frappe.get_all(
			doctype,
			or_filters=[[field, "like", f"%{word}%"] for field in fields for word in words],
			pluck="name",
		)

	@classmethod
	def anywhere(cls, doctype, text, fields):
		typed = [[doctype, field, "like", f"%{text}%"] for field in fields]
		named = cls.other_records(doctype, text, fields)
		return [*typed, [doctype, "name", "in", named]] if named else typed


class EverySpelling:
	"""For a test case: the theme's own rule, or the stand-in where the theme is not installed."""

	def setUp(self):
		super().setUp()
		if not spellings.rule():
			stand_in = patch.object(spellings, "rule", return_value=Rule)
			stand_in.start()
			self.addCleanup(stand_in.stop)


def put(doctype: str, name: str, **values):
	"""A row as it stands in the database: these tests read lists, they do not make the records the way a person does."""
	doc = frappe.new_doc(doctype)
	doc.update(values)
	doc.name = name
	doc.db_insert()


def make_owner():
	_make_account(OWNER, COMMERA_ADMIN)


def make_buyer():
	"""A customer of the portal, signed in: nothing of the dashboard is theirs."""
	_make_account(BUYER, "Customer")


def _make_account(email: str, role: str):
	frappe.get_doc(
		doctype="User",
		email=email,
		first_name="Zz",
		send_welcome_email=0,
		roles=[{"role": role}],
	).insert(ignore_permissions=True)


def at(address: str):
	"""What answers the dashboard at an address: ours, where neoffice_hooks.py puts it in the place of upstream's."""
	address = f"commera.api.admin.{address}"
	ours = frappe.get_hooks("override_whitelisted_methods").get(address) or [address]
	return frappe.get_attr(ours[-1])
