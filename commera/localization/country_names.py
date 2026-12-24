# //// Neoffice — added file (no upstream equivalent): a country is kept by its English name, the key of its record, and
# //// the merchant reads, sorts and looks it up in their own language. Upstream shows and searches the key alone.
import unicodedata

import frappe
from frappe import _
from frappe.utils.data import cstr


def get_country_options(search_text: str | None = None) -> list[dict[str, str]]:
	"""The countries a picker offers, by the name the reader knows; either name finds one."""
	wanted = fold(search_text)
	options = [{"label": _(name), "value": name} for name in frappe.get_all("Country", pluck="name")]
	found = [
		option for option in options if wanted in fold(option["label"]) or wanted in fold(option["value"])
	]
	return sorted(found, key=lambda option: fold(option["label"]))


def find_country(typed: str | None) -> str | None:
	"""The record of a country typed by either of its names."""
	wanted = fold(typed)
	names = (option["value"] for option in get_country_options(typed) if wanted in map(fold, option.values()))
	return next(names, None) if wanted else None


def fold(text: str | None) -> str:
	"""« Égypte » is found by « egypte » and sorted under E."""
	letters = unicodedata.normalize("NFKD", cstr(text).strip().casefold())
	return "".join(letter for letter in letters if not unicodedata.combining(letter))
