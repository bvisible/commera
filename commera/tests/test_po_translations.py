# //// Neoffice — added file (no upstream equivalent)
"""The PO catalogs of French, German and Italian: their format, what the check accepts, and that Frappe serves them."""

import tempfile
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.gettext.translate import compile_translations
from frappe.tests import IntegrationTestCase
from frappe.translate import get_all_translations, get_translations_from_apps

from commera.localization import neo_untranslated, untranslated
from commera.localization.neo_untranslated import LOCALE_DIR, POT_FILE, get_left_empty, read_po_messages
from commera.localization.untranslated import (
	TRANSLATIONS_DIR,
	Message,
	check_translations,
	get_app_translations,
	get_messages,
)

PO_LANGUAGES = ("fr", "de", "it")
HEADER = (
	'msgid ""\nmsgstr ""\n"Project-Id-Version: Commera VERSION\\n"\n"Language: {lang}\\n"\n'
	'"MIME-Version: 1.0\\n"\n"Content-Type: text/plain; charset=utf-8\\n"\n"Content-Transfer-Encoding: 8bit\\n"\n\n'
)


class TestPoCatalogs(IntegrationTestCase):
	def test_a_language_ships_in_one_format(self):
		# Frappe reads a language's CSV before its compiled PO, so two files in one language hide each other.
		for lang in ("ar", *PO_LANGUAGES):
			with self.subTest(lang=lang):
				has_csv = (TRANSLATIONS_DIR / f"{lang}.csv").exists()
				has_po = (LOCALE_DIR / f"{lang}.po").exists()
				self.assertNotEqual(
					has_csv, has_po, f"{lang} must be a CSV or a PO, not both and not neither"
				)

	def test_each_po_names_its_language(self):
		# An empty or wrong `Language:` makes `bench compile-po-to-mo` fail on an older Babel.
		for lang in PO_LANGUAGES:
			with self.subTest(lang=lang):
				self.assertIn(
					f'"Language: {lang}\\n"', (LOCALE_DIR / f"{lang}.po").read_text(encoding="utf-8")
				)

	def test_no_translation_repeats_its_source(self):
		# Frappe merges every app's dictionary: a word that repeats its source would erase another app's translation.
		# Under a context of ours it erases none, and is needed: without it « 2 packs » takes the « pack » of another app.
		for lang in PO_LANGUAGES:
			with self.subTest(lang=lang):
				repeated = [
					key
					for key, message in read_po_messages(lang).items()
					if message.string
					and not message.fuzzy
					and not message.context
					and message.string.strip() == message.id.strip()
				]
				self.assertEqual(repeated, [])

	def test_the_pot_holds_every_checked_string(self):
		# The translator works from the POT: a string it lacks is never offered for translation.
		keys = set(read_po_messages("pot", POT_FILE))
		missing = sorted(message.key for message in get_messages() if message.key not in keys)
		self.assertEqual(
			missing, [], "Run `bench generate-pot-file --app commera` and translate the new strings."
		)

	def test_frappe_serves_the_compiled_catalogs(self):
		compile_translations("commera", force=True)
		self.addCleanup(frappe.translate.clear_cache)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for lang in PO_LANGUAGES:
			with self.subTest(lang=lang):
				frappe.translate.clear_cache()
				sample = self.get_sample(lang)
				self.assertTrue(sample, f"{lang}.po has no phrase of its own to try")
				own = get_translations_from_apps(lang, apps=["commera"])
				merged = get_all_translations(lang)
				frappe.local.lang = lang
				for text, translation in sample:
					self.assertEqual(own.get(text), translation)
					self.assertEqual(merged.get(text), translation)
					self.assertEqual(frappe._(text), translation)

	def get_sample(self, lang):
		"""Phrases only Commera translates: a text another app translates is left empty in the PO (`keep_empty.txt`)."""
		sample = []
		for key, message in read_po_messages(lang).items():
			if key == message.id and len(key.split()) >= 3 and message.string:
				if not message.fuzzy and "{" not in key and "%" not in key:
					sample.append((key, message.string))
			if len(sample) == 5:
				break
		return sample


class TestPoCheck(IntegrationTestCase):
	def test_the_check_accepts_a_word_left_empty_on_purpose(self):
		messages = [
			Message("Your cart", None, "commera/themes/a.html", 1),
			Message("Cart", None, "commera/themes/a.html", 2),
			Message("Orders", None, "commera/themes/a.html", 3),
			Message("Draft", None, "commera/themes/a.html", 4),
			Message("Facebook", None, "commera/themes/a.html", 5),
			Message("Add", None, "commera/themes/a.html", 6),
			Message("Add", "verb", "commera/themes/a.html", 7),
			Message("Left over", None, "commera/themes/a.html", 8),
		]
		catalog = HEADER.format(lang="fr") + (
			'msgid "Your cart"\nmsgstr "Votre panier"\n\n'
			'# no opinion on purpose: a brand\n#, fuzzy\nmsgid "Facebook"\nmsgstr "Facebook"\n\n'
			'#, fuzzy\nmsgid "Left over"\nmsgstr "Reste"\n\n'
			'msgctxt "verb"\nmsgid "Add"\nmsgstr "Ajouter"\n'
		)
		pot = HEADER.format(lang="fr") + "".join(
			f'msgid "{text}"\nmsgstr ""\n\n'
			for text in ("Your cart", "Cart", "Orders", "Draft", "Facebook", "Add")
		)
		pot += 'msgctxt "verb"\nmsgid "Add"\nmsgstr ""\n'
		with self.catalog_files(catalog, pot, keep_empty="# on purpose\nDraft\nOrders\n"):
			with patch.object(untranslated, "get_messages", return_value=messages):
				problems = [(problem.message.text, problem.reason) for problem in check_translations("fr")]
				self.assertEqual(
					get_app_translations("fr"), {"Your cart": "Votre panier", "Add:verb": "Ajouter"}
				)
				self.assertEqual(get_left_empty("fr"), {"Facebook", "Draft", "Orders", "Add"})
		# "Cart" is listed nowhere; "Left over" is fuzzy without the marker, so it says nothing.
		self.assertEqual(problems, [("Cart", "untranslated"), ("Left over", "untranslated")])

	def test_the_check_rejects_a_translation_that_drops_a_placeholder(self):
		messages = [Message("{0} items", None, "commera/themes/a.html", 1)]
		catalog = HEADER.format(lang="de") + 'msgid "{0} items"\nmsgstr "Artikel"\n'
		with self.catalog_files(catalog, HEADER.format(lang="de")):
			with patch.object(untranslated, "get_messages", return_value=messages):
				problems = [(problem.message.text, problem.reason) for problem in check_translations("de")]
		self.assertEqual(problems, [("{0} items", "placeholders or tags differ")])

	def test_an_arabic_string_is_never_left_empty(self):
		# Arabic is a CSV: nothing is left empty on purpose there.
		self.assertEqual(get_left_empty("ar"), set())

	def catalog_files(self, catalog, pot, keep_empty=""):
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		root = Path(folder.name)
		for lang in ("fr", "de"):
			(root / f"{lang}.po").write_text(catalog, encoding="utf-8")
		(root / "main.pot").write_text(pot, encoding="utf-8")
		(root / "keep_empty.txt").write_text(keep_empty, encoding="utf-8")
		return _patched_locale(root)


def _patched_locale(root):
	from contextlib import ExitStack

	stack = ExitStack()
	stack.enter_context(patch.object(neo_untranslated, "LOCALE_DIR", root))
	stack.enter_context(patch.object(neo_untranslated, "POT_FILE", root / "main.pot"))
	stack.enter_context(patch.object(neo_untranslated, "KEEP_EMPTY_FILE", root / "keep_empty.txt"))
	stack.enter_context(patch.object(neo_untranslated, "CSV_DIR", root / "no-csv"))
	stack.enter_context(patch.object(untranslated, "TRANSLATIONS_DIR", root / "no-csv"))
	return stack
