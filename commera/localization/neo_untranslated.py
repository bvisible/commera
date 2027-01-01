# //// Neoffice — added file (no upstream equivalent): what the check of missing translations (untranslated.py) needs to
# //// know of our own ways: PO files, and the words of the theme's section schemas.
"""French, German and Italian ship as PO files (`commera/locale/<lang>.po`), Arabic stays upstream's CSV: one check for the
four languages. A bare word another app of the fleet translates better is left empty on purpose, and is not a defect."""

import io
import json
from pathlib import Path

from babel.messages.extract import extract_python
from babel.messages.pofile import read_po

from commera.shop_themes import template_overlay

PACKAGE = Path(__file__).resolve().parent.parent
CSV_DIR = PACKAGE / "translations"
LOCALE_DIR = PACKAGE / "locale"
# What `bench generate-pot-file` writes.
POT_FILE = LOCALE_DIR / "main.pot"
# The bare words the app leaves untranslated on purpose: one per line, `#` starts a comment.
KEEP_EMPTY_FILE = LOCALE_DIR / "keep_empty.txt"
# What this app never opens: upstream's own gift card (gift_cards/settings.py), its cloud, its invitation of users and the
# plugins one builds in Frappe's Studio, which no site of ours has. Their words wait for the day one of them opens.
NEVER_SHOWN = (
	"commera/api/admin/cloud.py",
	"commera/api/admin/custom_plugins.py",
	"commera/api/store_invite.py",
	"commera/gift_cards/",
	"commera/sdk/gift_cards.py",
	"commera/templates/emails/commera_gift_card_",
	"commera/themes/commera_standard/pages/gift_card",
	"dashboard/src/components/BulkGiftCardDialog.vue",
	"dashboard/src/components/CreateGiftCardProductDialog.vue",
	"dashboard/src/components/CustomPluginFrame.vue",
	"dashboard/src/components/IssueGiftCardDialog.vue",
	"dashboard/src/components/RecognizeBreakageDialog.vue",
	"dashboard/src/components/gift_cards/",
	"dashboard/src/components/settings/cloud/",
	"dashboard/src/components/settings/plugins/",
	"dashboard/src/data/bulkGiftCardBatch.js",
	"dashboard/src/data/cloudPlan.js",
	"dashboard/src/data/commeraCloud.js",
	"dashboard/src/data/customPluginState.js",
	"dashboard/src/data/giftCardIssuance.js",
	"dashboard/src/data/giftCards.js",
	"dashboard/src/pages/GiftCardDetail.vue",
	"dashboard/src/pages/GiftCards.vue",
)
THEME_SECTIONS = PACKAGE / "themes" / "commera_standard" / "sections"
# A `#, fuzzy` entry that repeats its source and carries this comment is a word that reads the same in the language
# (a brand, an acronym): Frappe does not compile a fuzzy entry, so the screen shows the source, as it should.
NO_OPINION = "no opinion on purpose"


# The PO files


def get_file_name(lang: str) -> str:
	"""The file that holds Commera's own translations in `lang`."""
	return f"{lang}.csv" if is_csv(lang) else f"{lang}.po"


def is_csv(lang: str) -> bool:
	return (CSV_DIR / f"{lang}.csv").exists()


def get_translations(lang: str) -> dict[str, str]:
	"""A fuzzy entry is not compiled, so it says nothing."""
	return {key: message.string for key, message in read_po_messages(lang).items() if is_translated(message)}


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


def leave_out_left_empty(messages: list, translations: dict[str, str], lang: str) -> list:
	"""The messages to check: one left empty on purpose is no defect."""
	left_empty = get_left_empty(lang)
	return [message for message in messages if translations.get(message.key) or message.key not in left_empty]


def get_left_empty(lang: str) -> set[str]:
	"""Keys a PO language leaves untranslated on purpose: a word said through a context, one in `keep_empty.txt`
	(another app of the fleet translates it), and a fuzzy entry marked `no opinion on purpose`."""
	if is_csv(lang):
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


# The files of the theme


def get_shown(files: list[Path], lang: str | None) -> list[Path]:
	"""The files whose words a PO language owes: all but those of what is never opened here."""
	if not lang or is_csv(lang):
		return files
	return [file for file in files if not get_address(file).startswith(NEVER_SHOWN)]


def get_address(file: Path) -> str:
	return file.resolve().relative_to(PACKAGE.parent).as_posix()


def get_drawn(files: list[Path]) -> list[Path]:
	"""A template of ours is read in place of the one of upstream's that nobody is shown."""
	return [Path(template_overlay.find_drawn(file)) for file in files]


def get_theme_schemas() -> list[Path]:
	return sorted(THEME_SECTIONS.glob("*.json"))


def extract_schema_labels(path: Path, content: str) -> list[tuple[int, str, None]]:
	"""The words of a section schema as an extractor gives them, nothing for another file."""
	return [(1, word, None) for word in theme_schema_labels(content)] if path.suffix == ".json" else []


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


def readable_name(code: str) -> str:
	"""The name the editor shows for an option or a page code, as the dashboard builds it (`readableName`)."""
	words = code.replace("_", " ").replace("-", " ")
	return words[:1].upper() + words[1:]


# Python


def extract_messages_from_python_code(code: str) -> list[tuple[int, str, str | None]]:
	"""In place of Frappe's own, on 15 and 16: babel gives one argument as a bare string, which Frappe splits into a text
	and a context, so the message "No" came out as "N" in context "o"."""
	messages = []
	for line, _function, args, _comments in extract_python(
		io.BytesIO(code.encode()), keywords=["_", "_lt", "N_"], comment_tags=(), options={}
	):
		if not isinstance(args, tuple):
			args = (args,)
		if args and args[0]:
			messages.append((line, args[0], args[1] if len(args) == 2 else None))
	return messages
