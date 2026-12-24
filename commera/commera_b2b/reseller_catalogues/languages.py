# //// Neoffice — added file (no upstream equivalent). The language a catalogue, a feed or a sheet speaks.
"""The language of the texts of a catalogue: the shop's own, or one of those its website speaks. The words around the products
come from the app's catalogue, their names and descriptions from the shop's translations, as a visitor of those pages reads them."""

from contextlib import contextmanager

import frappe

from commera import merchant_feed_languages
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.localization import get_localization, theme_content
from commera.localization.languages import get_display_names


def get_own() -> str:
	"""The language the shop writes its products in."""
	engine = theme_content.get_engine()
	return (engine.source_language() if engine else None) or get_localization().default_language.code


def get_offer() -> list[dict]:
	"""[{code, label}] of the shop's languages, its own first."""
	codes = dict.fromkeys([get_own(), *merchant_feed_languages.get_languages()])
	return [{"code": code, "label": get_display_names(code)[1].capitalize()} for code in codes]


def clean(code) -> str:
	"""A language the shop offers; its own when none is asked for."""
	if code in (None, ""):
		return get_own()
	if code not in [language["code"] for language in get_offer()]:
		raise Refused("bad_option")
	return code


@contextmanager
def speaking(code: str | None):
	"""Everything read and worded inside is in `code`, the shop's own language when it no longer offers that one."""
	own = get_own()
	with merchant_feed_languages.speaking(code if code in merchant_feed_languages.get_languages() else own):
		yield
