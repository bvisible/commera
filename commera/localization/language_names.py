# //// Neoffice — added file (no upstream equivalent)
"""The name of a language in the words of the merchant who reads it. Upstream shows the English name of every language on
the dashboard: « German », « Swiss High German ». The shop still reads `name` and `endonym` of a Language."""

from functools import lru_cache

import frappe

from commera.localization.languages import FALLBACK_LANGUAGE, Language, get_display_names, parse_locale


def as_admin_dict(language: Language) -> dict:
	"""The language as the dashboard reads it."""
	return {**language.as_dict(), "name": get_name_in(language.code, frappe.local.lang)}


def get_choice(language: Language) -> dict:
	"""The language in a list the merchant picks from."""
	return {"code": language.code, "name": get_name_in(language.code, frappe.local.lang)}


@lru_cache(maxsize=512)
def get_name_in(code: str, reader: str | None) -> str:
	"""« Allemand », « Allemand (Suisse) »: Babel knows every language in every other, the catalogues of the site hold
	four of them, in French only."""
	locale, reading = parse_locale(code), parse_locale(reader or FALLBACK_LANGUAGE)
	name = locale.get_display_name(reading) if locale and reading else None
	return name[:1].upper() + name[1:] if name else get_display_names(code)[0]
