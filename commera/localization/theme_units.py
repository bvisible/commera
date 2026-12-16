# //// Neoffice — added file (no upstream equivalent)
"""The texts of the page sections of the shop's theme, for the Neoffice theme's translations: the theme translates them
(hook `neoffice_translation_sources`), and a page shows them in the language of the theme's address."""

import copy

import frappe

from commera.localization import theme_content
from commera.shop_themes.doctype.shop_theme.shop_theme import get_theme_context, resolve_active_theme
from commera.shop_themes.section_text import get_default_language, iter_text_settings, with_translation
from commera.shop_themes.sections import get_inherited_layout, get_pages, get_source

SHOP_THEME = "Shop Theme"


def documents() -> list[str]:
	"""The themes with texts to translate now: the live one, when its pages are made of sections."""
	theme = resolve_active_theme()
	return [theme] if theme and get_sections_context(theme) else []


def get_sections_context(theme: str) -> dict | None:
	context = get_theme_context(theme)
	return context if context.get("theme_type") == "Sections" and context.get("dirs") else None


def units_of(theme: str) -> list[dict]:
	"""Each text of the theme's pages as {"row_name": "page/section[/block]", "fieldname": setting id, "text", "role"}."""
	context = get_sections_context(theme)
	if not context:
		return []
	default = get_default_language()
	units = []
	for page in get_pages(context["dirs"]):
		layout = get_inherited_layout(context["names"], context["dirs"], page)
		for text in iter_text_settings(context["dirs"], layout):
			if source := get_unit_source(text, default):
				units.append(
					{
						"row_name": f"{page}/{text.path}",
						"fieldname": text.id,
						"text": source,
						"role": text.label,
					}
				)
	return units


def get_unit_source(text, default: str) -> str:
	"""What the pages show in the shop's language: the theme's own text reads through `_()` (sections.get_setting_value)."""
	source = get_source(text.value, default)
	if source and source == text.setting.get("default"):
		return frappe._(source, lang=default)
	return source


def localize_layout(theme_context: dict, page: str, layout: dict) -> dict:
	"""`layout` with the theme's translations of its texts, in the language of the theme's address. A copy: the layout
	may be the cached one."""
	language = theme_content.get_language()
	if not language:
		return layout
	try:
		found = theme_content.get_engine().get_document_translations(
			SHOP_THEME, theme_context["theme_name"], language
		)
	except Exception:  # a failure of the theme costs the translation, never the page
		theme_content.report_failure("Theme content: reading section translations failed")
		return layout
	if not found:
		return layout
	layout = copy.deepcopy(layout)
	default = get_default_language()
	for text in iter_text_settings(theme_context["dirs"], layout):
		if ours := found.get((f"{page}/{text.path}", text.id)):
			text.set(with_translation(text.value, language, ours, default))
	return layout


def mark_theme_texts(doc=None, method=None):
	"""Theme Layout, Shop Theme and Shop Theme Settings changes: the theme reads the texts again."""
	try:
		from neoffice_theme.translation import changes
	except ImportError:
		return
	for theme in documents():
		changes.mark(SHOP_THEME, theme)
