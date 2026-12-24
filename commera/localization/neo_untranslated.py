# //// Neoffice — added file (no upstream equivalent)
"""What of the shop's texts has no translation yet, read in the PO files (upstream reads CSV files)."""

import io
import json
from pathlib import Path

from babel.messages.extract import extract_python
from babel.messages.pofile import read_po

from commera.localization import untranslated as upstream

# A `#, fuzzy` entry that repeats its source and carries this comment is a word that reads the same in the language
# (a brand, an acronym): Frappe does not compile a fuzzy entry, so the screen shows the source, as it should.
NO_OPINION = "no opinion on purpose"


# Where the translations of a language live (a CSV for Arabic, a PO for the others).
def get_translation_file(lang: str) -> Path:
	"""The file that holds Commera's own translations in `lang`: the CSV when there is one, else the PO."""
	path = upstream.TRANSLATIONS_DIR / f"{lang}.csv"
	return path if path.exists() else upstream.LOCALE_DIR / f"{lang}.po"


# The PO side of the check (the PO catalogs, the fuzzy entries, the words left empty).
def read_po_messages(lang: str, path: Path | None = None) -> dict:
	"""{key: Babel message} of a PO file, keyed as Frappe keys it. Plural entries have no place in Commera's UI."""
	path = path or upstream.LOCALE_DIR / f"{lang}.po"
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
	if (upstream.TRANSLATIONS_DIR / f"{lang}.csv").exists():
		return set()
	po = read_po_messages(lang)
	left_empty = {
		key for key, message in po.items() if message.fuzzy and NO_OPINION in " ".join(message.user_comments)
	}
	pot = read_po_messages(lang, upstream.POT_FILE)
	contexted = {message.id for message in pot.values() if message.context}
	declared = read_keep_empty()
	for message in pot.values():
		if not message.context and (message.id in contexted or message.id in declared):
			left_empty.add(message.id)
	return left_empty


def read_keep_empty() -> set[str]:
	if not upstream.KEEP_EMPTY_FILE.exists():
		return set()
	lines = upstream.KEEP_EMPTY_FILE.read_text(encoding="utf-8").splitlines()
	return {line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")}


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


def extract_python_messages(code: str) -> list[tuple[int, str, str | None]]:
	# babel gives one argument as a bare string, which Frappe's extractor splits into a text and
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
