# //// Neoffice — added file (no upstream equivalent)
"""Rename what would collide with the apps Commera is installed beside; run it again after each merge of upstream.

`python3 scripts/neoffice_renames.py` applies the renames, `--check` lists what an upstream merge brought back.
"""

import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent

# Module and doctype names are global to a site: `payments` owns "Payment Gateways", a theme owns "Content Translation".
# A template name is too, and needs no rename: Commera's loader does not answer another app's (commera/neoffice_templates.py).
MOVES = [
	("commera/payment_gateways", "commera/commera_payment_gateways"),
	(
		"commera/commera_ecommerce/doctype/content_translation",
		"commera/commera_ecommerce/doctype/commera_content_translation",
	),
	(
		"commera/commera_ecommerce/doctype/commera_content_translation/content_translation.json",
		"commera/commera_ecommerce/doctype/commera_content_translation/commera_content_translation.json",
	),
	(
		"commera/commera_ecommerce/doctype/commera_content_translation/content_translation.py",
		"commera/commera_ecommerce/doctype/commera_content_translation/commera_content_translation.py",
	),
]

# (old text, new text); a negative look-behind keeps a rename from being applied twice.
TEXT = [
	(r"commera\.payment_gateways\b", "commera.commera_payment_gateways"),
	(r'"commera" / "payment_gateways"', '"commera" / "commera_payment_gateways"'),
	(r'"Payment Gateways"', '"Commera Payment Gateways"'),
	# Between quotes only: a docstring or a comment that speaks of it stays as upstream wrote it.
	(r"(?<=[\"'`])Content Translation(?=[\"'`])", "Commera Content Translation"),
	(r"(?<![A-Za-z])ContentTranslation\b", "CommeraContentTranslation"),
	(
		r"doctype\.content_translation\.content_translation\b",
		"doctype.commera_content_translation.commera_content_translation",
	),
]
MODULES_TXT = ("commera/modules.txt", "Payment Gateways", "Commera Payment Gateways")
SKIP = {"scripts/neoffice_renames.py", "commera/tests/test_neoffice_renames.py", "docs/frappe-15.md"}
# neoffice_theme's own doctype is named "Content Translation" (the shop listens to it, 85f7e794): the lines that mean
# it, by what they start with, are not the old name. A rename never reaches them.
KEEP = {
	# Upstream's file, untouched: neoffice_hooks.py gives the doctype its name here.
	"commera/hooks.py": ('"Content Translation": {', '"Content Translation",'),
	"commera/neoffice_hooks.py": ('"Content Translation": {', 'OTHER_NAMES = {"Content Translation":'),
	"commera/tests/test_merchant_feed_languages.py": ('DOCTYPE = "Content Translation"',),
	"commera/localization/theme_store.py": ('"""Content Translation (the theme\'s store)',),
	# //// Neoffice — the module `payments` owns is named "Payment Gateways" on purpose: these two lines name it to hand it over.
	"commera/patches/rename_payment_gateways_module.py": ('OLD_MODULE = "Payment Gateways"',),
	"commera/webshop_migration.py": ('PAYMENTS_MODULE = "Payment Gateways"',),
}


def tracked_files() -> list[str]:
	out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
	return [name for name in out.decode().split("\0") if name and name not in SKIP]


def read(path: pathlib.Path) -> str | None:
	try:
		return path.read_text(encoding="utf-8")
	except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):  # a link to a folder is a tracked file
		return None


def shield(name: str, text: str) -> tuple[str, list[str]]:
	"""The lines of KEEP swapped for placeholders, and the lines they stood for."""
	kept = []

	def hide(match):
		kept.append(match.group(0))
		return f"\0kept{len(kept) - 1}\0"

	for start in KEEP.get(name, ()):
		text = re.sub(rf"^[ \t]*{re.escape(start)}.*$", hide, text, flags=re.M)
	return text, kept


def unshield(text: str, kept: list[str]) -> str:
	for index, line in enumerate(kept):
		text = text.replace(f"\0kept{index}\0", line)
	return text


def leftovers() -> list[str]:
	"""Files that still carry an old name, as `path: pattern`."""
	found = []
	for name in tracked_files():
		text = read(ROOT / name)
		if text is None:
			continue
		text, _kept = shield(name, text)
		for old, _new in TEXT:
			if re.search(old, text):
				found.append(f"{name}: {old}")
	modules_path, old_line, _new_line = MODULES_TXT
	lines = (read(ROOT / modules_path) or "").splitlines()
	if old_line in lines:
		found.append(f"{modules_path}: {old_line}")
	for old, _new in MOVES:
		if (ROOT / old).exists():
			found.append(f"{old}: still at the old path")
	return found


def apply() -> int:
	for old, new in MOVES:
		if (ROOT / old).exists():
			(ROOT / new).parent.mkdir(parents=True, exist_ok=True)
			subprocess.run(["git", "mv", old, new], cwd=ROOT, check=True)
	changed = 0
	for name in tracked_files():
		path = ROOT / name
		text = read(path)
		if text is None:
			continue
		new_text, kept = shield(name, text)
		for old, new in TEXT:
			new_text = re.sub(old, new, new_text)
		new_text = unshield(new_text, kept)
		if name == MODULES_TXT[0]:
			new_text = re.sub(rf"^{MODULES_TXT[1]}$", MODULES_TXT[2], new_text, flags=re.M)
		if new_text != text:
			path.write_text(new_text, encoding="utf-8")
			changed += 1
	return changed


if __name__ == "__main__":
	if "--check" in sys.argv:
		problems = leftovers()
		print("\n".join(problems) or "no old name left")
		sys.exit(1 if problems else 0)
	print(f"{apply()} files rewritten; {len(leftovers())} old names left")
