# //// Neoffice — added file (no upstream equivalent): Google's own list of product categories, to choose from by name.
"""Google publishes its product categories as one text per language, each line `772 - Adult`. The number is the same in every
language: it is what the shop keeps. The list is read from Google when a merchant first looks for one, and kept a month."""

import frappe
import requests
from frappe.utils import cint, cstr

from commera.search.spellings import finder

ADDRESS = "https://www.google.com/basepages/producttype/taxonomy-with-ids.{0}.txt"
# The lists Google publishes, by the language the merchant reads Neoffice in.
LISTS = {
	"fr": "fr-FR",
	"de": "de-DE",
	"it": "it-IT",
	"en": "en-US",
	"es": "es-ES",
	"nl": "nl-NL",
	"pt": "pt-BR",
}
KEPT_SECONDS = 30 * 24 * 60 * 60
# A list that could not be read is not asked for again at every key pressed.
RETRY_SECONDS = 5 * 60
SHOWN = 30
SHOWN_SEPARATOR = " \u203a "


def get_categories(language: str | None = None) -> dict[str, str]:
	"""{number: "Home > Kitchen > Plates"} in the reader's language, empty when Google cannot be reached."""
	code = LISTS.get(cstr(language or frappe.local.lang)[:2], LISTS["en"])
	key = f"commera:google_taxonomy:{code}"
	if (kept := frappe.cache.get_value(key)) is not None:
		return kept
	categories = read_list(code)
	frappe.cache.set_value(key, categories, expires_in_sec=KEPT_SECONDS if categories else RETRY_SECONDS)
	return categories


def read_list(code: str) -> dict[str, str]:
	try:
		answer = requests.get(ADDRESS.format(code), timeout=10)
		answer.raise_for_status()
	except requests.RequestException:
		frappe.logger("commera.discovery.merchant_feed").exception(
			"Could not read Google's list of categories"
		)
		return {}
	return parse_list(answer.content.decode("utf-8", "replace"))


def parse_list(text: str) -> dict[str, str]:
	categories = {}
	for line in text.splitlines():
		number, separator, path = line.partition(" - ")
		if separator and number.strip().isdigit():
			categories[number.strip()] = path.strip()
	return categories


def search(text: str) -> list[dict]:
	"""The categories whose path holds every word typed; the nearest to the root first, then the shortest."""
	words = cstr(text).lower().split()
	categories = get_categories()
	if len(words) == 1 and words[0] in categories:
		return [as_option(words[0], categories)]
	holds_them = finder(text)
	found = [number for number, path in categories.items() if holds_them(path)]
	found.sort(key=lambda number: (categories[number].count(" > "), len(categories[number]), cint(number)))
	return [as_option(number, categories) for number in found[:SHOWN]]


def as_option(number: str, categories: dict[str, str]) -> dict:
	return {"value": number, "label": get_label(number, categories)}


def get_label(value: str | None, categories: dict[str, str] | None = None) -> str:
	"""The path of a number, as the merchant reads it; what an old shop typed in full stays as it was typed."""
	value = cstr(value).strip()
	categories = get_categories() if categories is None and value.isdigit() else categories or {}
	return categories.get(value, value).replace(" > ", SHOWN_SEPARATOR)
