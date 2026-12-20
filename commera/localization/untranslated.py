"""Find UI strings in the starter theme, SDK, API, storefront package and dashboard
with missing translations or broken markup in an app translation file."""

# //// Neoffice — French, German and Italian ship as PO files (`commera/locale/<lang>.po`, Neoffice rule: PO only, never
# a CSV), Arabic stays the upstream CSV. This module reads both, so the same check holds for the four languages.

import io
import json  # //// Neoffice — reads the section schemas of the theme
import os
import re
from collections import Counter
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from string import Formatter

from babel.messages.extract import extract_python
from babel.messages.pofile import read_po  # //// Neoffice — reads the PO catalogs.
from frappe.gettext.extractors.utils import extract_messages_from_code
from frappe.translate import (
	extract_messages_from_javascript_code,
	read_csv_file,
)

import commera
from commera.localization.javascript import extract_client_t_messages

APP_ROOT = Path(commera.__file__).resolve().parent.parent
TRANSLATIONS_DIR = APP_ROOT / "commera" / "translations"
# //// Neoffice — the PO languages: the catalogs, the POT that `bench generate-pot-file` writes, and the bare words
# the app leaves untranslated on purpose (one per line, `#` starts a comment).
LOCALE_DIR = APP_ROOT / "commera" / "locale"
POT_FILE = LOCALE_DIR / "main.pot"
KEEP_EMPTY_FILE = LOCALE_DIR / "keep_empty.txt"
# A `#, fuzzy` entry that repeats its source and carries this comment is a word that reads the same in the language
# (a brand, an acronym): Frappe does not compile a fuzzy entry, so the screen shows the source, as it should.
NO_OPINION = "no opinion on purpose"

# Paths are relative to the app root. The starter theme also renders the shared language switcher.
SOURCES = (
	"commera/themes/commera_standard",
	"commera/templates/macros/language_switcher.html",
	# //// Neoffice — the two carousels a Builder page includes (builder_blocks.py).
	"commera/templates/includes/product_carousel.html",
	"commera/templates/includes/brand_carousel.html",
	"commera/sdk",
	"commera/api",
	"commera/orders",
	"commera/catalog",
	"commera/checkout",
	"commera/product_options.py",
	"commera/cart_charges.py",
	"commera/cart_stock.py",
	"commera/checkout_state.py",
	"commera/order_access.py",
	"commera/shopper_auth.py",
	"commera/shipping/tracking.py",
	"commera/list_query.py",
	"commera/analytics/queries.py",
	"commera/reviews.py",
	"commera/shop_pages.py",
	"commera/markdown_pages",
	"commera/llms_txt.py",
	"packages/storefront",
	"packages/plugin-kit",
	"dashboard/src",
)
SKIPPED_DIRS = {"node_modules", "test", "tests", "dist", "__pycache__"}
EXTENSIONS = (".py", ".js", ".vue", ".html")

PLACEHOLDER_PATTERN = re.compile(r"%(?:\(\w+\))?[sd]|</?[a-zA-Z][\w-]*")


@dataclass(frozen=True)
class Message:
	text: str
	context: str | None
	path: str
	line: int

	@property
	def key(self) -> str:
		return f"{self.text}:{self.context}" if self.context else self.text


@dataclass(frozen=True)
class Problem:
	message: Message
	reason: str

	def __str__(self) -> str:
		return f"{self.message.path}:{self.message.line}: {self.reason}: {self.message.key!r}"


def check_translations(lang: str) -> list[Problem]:
	"""Every UI string with no translation in `lang`, or whose translation drops or adds markup."""
	translations = get_app_translations(lang)
	# //// Neoffice — what a PO language leaves untranslated on purpose is not a defect.
	left_empty = get_left_empty(lang)
	problems = []
	for message in get_messages():
		translation = translations.get(message.key)
		if not translation:
			# //// Neoffice — see `left_empty` above.
			if message.key not in left_empty:
				problems.append(Problem(message, "untranslated"))
		elif not markup_matches(message.text, translation):
			problems.append(Problem(message, "placeholders or tags differ"))
	return problems


def get_messages() -> list[Message]:
	"""The translatable strings of the checked sources, one per key, at their first location."""
	messages = {}
	for path in get_source_files():
		for message in extract_messages(path):
			messages.setdefault(message.key, message)
	return list(messages.values())


# //// Neoffice — added: where the translations of a language live (a CSV for Arabic, a PO for the others).
def get_translation_file(lang: str) -> Path:
	"""The file that holds Commera's own translations in `lang`: the CSV when there is one, else the PO."""
	path = TRANSLATIONS_DIR / f"{lang}.csv"
	return path if path.exists() else LOCALE_DIR / f"{lang}.po"


def get_app_translations(lang: str) -> dict[str, str]:
	"""Commera's own translation file, keyed as Frappe keys it: `text` or `text:context`."""
	path = TRANSLATIONS_DIR / f"{lang}.csv"
	if not path.exists():
		# //// Neoffice — a language without a CSV is a PO language. A fuzzy entry is not compiled, so it says nothing.
		return {
			key: message.string for key, message in read_po_messages(lang).items() if is_translated(message)
		}
	translations = {}
	for row in read_csv_file(path):
		if len(row) < 2:
			continue
		text, translation = row[0].replace("\\n", "\n"), row[1].replace("\\n", "\n").strip()
		context = row[2] if len(row) > 2 else None
		translations[f"{text}:{context}" if context else text] = translation
	return translations


# //// Neoffice — added: the PO side of the check (the PO catalogs, the fuzzy entries, the words left empty).
def read_po_messages(lang: str, path: Path | None = None) -> dict:
	"""{key: Babel message} of a PO file, keyed as Frappe keys it. Plural entries have no place in Commera's UI."""
	path = path or LOCALE_DIR / f"{lang}.po"
	if not path.exists():
		return {}
	with open(path, "rb") as file:
		catalog = read_po(file)
	return {
		f"{message.id}:{message.context}" if message.context else message.id: message
		for message in catalog
		if message.id and isinstance(message.id, str)
	}


def is_translated(message) -> bool:
	return bool(message.string) and isinstance(message.string, str) and not message.fuzzy


def get_left_empty(lang: str) -> set[str]:
	"""Keys a PO language leaves untranslated on purpose: a word said through a context, one in `keep_empty.txt`
	(another app of the fleet translates it), and a fuzzy entry marked `no opinion on purpose`."""
	if (TRANSLATIONS_DIR / f"{lang}.csv").exists():
		return set()
	po = read_po_messages(lang)
	left_empty = {
		key for key, message in po.items() if message.fuzzy and NO_OPINION in " ".join(message.user_comments)
	}
	pot = read_po_messages(lang, POT_FILE)
	contexted = {message.id for message in pot.values() if message.context}
	declared = read_keep_empty()
	for message in pot.values():
		if not message.context and (message.id in contexted or message.id in declared):
			left_empty.add(message.id)
	return left_empty


def read_keep_empty() -> set[str]:
	if not KEEP_EMPTY_FILE.exists():
		return set()
	lines = KEEP_EMPTY_FILE.read_text(encoding="utf-8").splitlines()
	return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


def get_source_files() -> list[Path]:
	files = []
	for source in SOURCES:
		path = APP_ROOT / source
		if path.is_file():
			files.append(path)
			continue
		for base, dirs, names in os.walk(path):
			dirs[:] = sorted(name for name in dirs if name not in SKIPPED_DIRS)
			files.extend(Path(base, name) for name in sorted(names) if name.endswith(EXTENSIONS))
	# //// Neoffice — the theme editor says the words written in the section schemas.
	files.extend(sorted((APP_ROOT / "commera" / "themes" / "commera_standard" / "sections").glob("*.json")))
	return files


# //// Neoffice — added: the words of the theme's section schemas (also `gettext_extractors.extract_theme_labels`).


def readable_name(code: str) -> str:
	"""The name the editor shows for an option or a page code, as the dashboard builds it (`readableName`)."""
	words = code.replace("_", " ").replace("-", " ")
	return words[:1].upper() + words[1:]


def theme_schema_labels(content: str) -> list[str]:
	"""The words a section schema of a theme shows in the theme editor: the names, categories, labels and help of the
	section, its settings and its blocks, and the names of the options and pages it lists."""
	words = []

	def walk(node):
		words.extend(
			node[key] for key in ("name", "category", "label", "info") if isinstance(node.get(key), str)
		)
		for code in [*node.get("options", []), *node.get("pages", [])]:
			if isinstance(code, str) and not code.isdigit():
				words.append(readable_name(code))
		for setting in node.get("settings", []):
			walk(setting)
		for block in node.get("blocks", {}).values():
			walk(block)

	walk(json.loads(content))
	return [word for word in words if word]


def extract_messages(path: Path) -> list[Message]:
	"""Frappe's own extractors, as `bench get-untranslated` runs them, plus `t()` calls."""
	code = path.read_text(encoding="utf-8")
	if path.suffix == ".json":  # //// Neoffice — a section schema of the theme
		found = [(1, word, None) for word in theme_schema_labels(code)]
	elif path.suffix == ".py":
		found = extract_python_messages(code)
	else:
		found = [tuple(row) for row in extract_messages_from_code(code)]
		try:
			found += extract_client_t_messages(code, markup=path.suffix != ".js")
		except ValueError as error:
			raise ValueError(f"{path}: {error}") from error
	if path.suffix == ".js":
		found += extract_messages_from_javascript_code(code)
	shown_path = str(path.relative_to(APP_ROOT) if path.is_relative_to(APP_ROOT) else path)
	return [Message(text, context, shown_path, line) for line, text, context in found]


def extract_python_messages(code: str) -> list[tuple[int, str, str | None]]:
	# //// Neoffice — babel gives one argument as a bare string, which Frappe's extractor splits into a text and
	# a context: the message "No" came out as "N" in context "o". Frappe 15 and 16 both do it.
	messages = []
	for line, _function, args, _comments in extract_python(
		io.BytesIO(code.encode()), keywords=["_", "_lt", "N_"], comment_tags=(), options={}
	):
		if not isinstance(args, tuple):
			args = (args,)
		if args and args[0]:
			messages.append((line, args[0], args[1] if len(args) == 2 else None))
	return messages


def markup_matches(source: str, translation: str) -> bool:
	try:
		return get_markup(source) == get_markup(translation)
	except ValueError:
		return False


def get_markup(text: str) -> Counter:
	parser = TranslationHTMLParser()
	parser.feed(text)
	if parser.stack:
		raise ValueError("unclosed HTML tag")
	markup = Counter(PLACEHOLDER_PATTERN.findall(text))
	for _, field, spec, conversion in Formatter().parse(text):
		if field is not None:
			markup[(field, spec, conversion)] += 1
			markup.update(get_markup(spec))
	return markup


class TranslationHTMLParser(HTMLParser):
	VOID_TAGS = frozenset(
		{
			"area",
			"base",
			"br",
			"col",
			"embed",
			"hr",
			"img",
			"input",
			"link",
			"meta",
			"param",
			"source",
			"track",
			"wbr",
		}
	)

	def __init__(self):
		super().__init__()
		self.stack = []

	def handle_starttag(self, tag, attrs):
		if tag not in self.VOID_TAGS:
			self.stack.append(tag)

	def handle_startendtag(self, tag, attrs):
		pass

	def handle_endtag(self, tag):
		if not self.stack or self.stack.pop() != tag:
			raise ValueError("mis-nested HTML tags")
