# //// Neoffice — added file (no upstream equivalent)
"""Babel extractor for `bench generate-pot-file`: Frappe's extractor for the file kind, plus its static `t()` calls
(`babel_extractors.csv` maps the storefront package, the dashboard and the starter theme here)."""

import io
from pathlib import Path

from frappe.gettext.extractors.html_template import extract as extract_html_template
from frappe.gettext.extractors.javascript import extract as extract_javascript

from commera.localization.javascript import extract_client_t_messages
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
