# //// Neoffice — added file (no upstream equivalent)
"""Babel extractors (`babel_extractors.csv`): Frappe's one plus static `t()` calls of the storefront,
dashboard and theme, custom field labels and the words of the theme's section schemas, which no call marks."""

import ast
import io
from pathlib import Path

from frappe.gettext.extractors.html_template import extract as extract_html_template
from frappe.gettext.extractors.javascript import extract as extract_javascript
from frappe.gettext.extractors.python import extract as extract_python

from commera.localization.javascript import extract_client_t_messages
from commera.localization.neo_untranslated import theme_schema_labels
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
	"""The labels and descriptions written in custom field definitions, plus the file's own `_()` calls."""
	content = fileobj.read()
	yield from extract_python(io.BytesIO(content), keywords, comment_tags, options)

	for node in ast.walk(ast.parse(content)):
		if not isinstance(node, ast.Dict):
			continue
		for key, value in zip(node.keys, node.values, strict=True):
			if not (isinstance(key, ast.Constant) and key.value in ("label", "description")):
				continue
			if isinstance(value, ast.Constant) and value.value:
				yield value.lineno, "gettext", value.value, []


def extract_theme_labels(fileobj, keywords, comment_tags, options):
	"""The words of a section schema, for `bench generate-pot-file`."""
	for word in theme_schema_labels(fileobj.read().decode("utf-8")):
		yield 1, "gettext", word, []
