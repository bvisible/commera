# //// Neoffice — added file (no upstream equivalent)
"""Babel extractors (`babel_extractors.csv`): Frappe's one plus static `t()` calls of the storefront,
dashboard and theme, custom field labels and the words of the theme's section schemas, which no call marks."""

import io
from importlib import import_module
from itertools import chain
from pathlib import Path

from frappe.gettext.extractors.html_template import extract as extract_html_template
from frappe.gettext.extractors.javascript import extract as extract_javascript
from frappe.gettext.extractors.python import extract as extract_python

from commera.localization.javascript import extract_client_t_messages
from commera.localization.neo_untranslated import PACKAGE, theme_schema_labels
from commera.localization.untranslated import SKIPPED_DIRS


def extract(fileobj, keywords, comment_tags, options):
	content = fileobj.read()
	path = Path(fileobj.name)
	is_script = path.suffix == ".js"
	frappe_extract = extract_javascript if is_script else extract_html_template
	yield from frappe_extract(io.BytesIO(content), keywords, comment_tags, options)
	if SKIPPED_DIRS.intersection(path.parts):
		return

	try:
		calls = extract_client_t_messages(content.decode("utf-8"), markup=not is_script)
	except ValueError:
		# A dynamic argument: `bench commera check-translations` names the file and the line.
		return
	for line, text, _context in calls:
		yield line, "gettext", text, []


def extract_field_labels(fileobj, keywords, comment_tags, options):
	"""The words of the custom fields a module defines, plus the file's own `_()` calls."""
	content = fileobj.read()
	yield from extract_python(io.BytesIO(content), keywords, comment_tags, options)
	path = Path(fileobj.name).resolve().relative_to(PACKAGE.parent)
	lines = content.decode("utf-8").splitlines()
	for word in sorted(field_words(import_module(".".join(path.with_suffix("").parts)))):
		yield (
			next((number for number, line in enumerate(lines, 1) if word in line), 1),
			"gettext",
			word,
			[],
		)


def field_words(module) -> set[str]:
	"""The label, the description and the choices of each field `module` defines, read from what it builds and not from
	its text: a good part is made by a call, in a loop or from a list that stands elsewhere."""
	parts = module.FIELDS.values() if hasattr(module, "FIELDS") else [module.CUSTOM_FIELDS]
	words = set()
	for by_doctype in parts:
		for field in chain.from_iterable(by_doctype.values()):
			words.update((field.get("label"), field.get("description")))
			if field.get("fieldtype") == "Select":
				words.update((field.get("options") or "").split("\n"))
	return {word for word in words if word}


def extract_theme_labels(fileobj, keywords, comment_tags, options):
	"""The words of a section schema, for `bench generate-pot-file`."""
	for word in theme_schema_labels(fileobj.read().decode("utf-8")):
		yield 1, "gettext", word, []
