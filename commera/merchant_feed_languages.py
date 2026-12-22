# //// Neoffice — added file (no upstream equivalent): the feed of a language of the website profile, as the old shop made it.
"""Google compares each item of a feed with the page it links. So the German feed holds only the products whose page is
fully in German, and says which texts a machine translated and no person read."""

import os
from contextlib import contextmanager
from typing import NamedTuple

import frappe

from commera.localization import theme_content

NOT_TRANSLATED = "not_translated"
NAME, LONG, SHORT = "web_item_name", "web_long_description", "short_description"
# What Google asks to be told of a text made by a model.
MACHINE = "trained_algorithmic_media"
UNSET = object()


class Text(NamedTuple):
	text: str
	by_a_person: bool


class ProductTexts(NamedTuple):
	title: Text
	description: Text | None


def get_languages() -> list[str]:
	"""The languages of the website profile besides the site's own: each has its feed."""
	engine = theme_content.get_engine()
	return list(engine.site_languages()) if engine else []


@contextmanager
def speaking(language: str):
	"""Everything read inside is read as a visitor of the pages in `language` reads it."""
	names = ("content_language", "lang")
	before = {name: getattr(frappe.local, name, UNSET) for name in names}
	frappe.local.content_language = frappe.local.lang = language
	try:
		yield
	finally:
		for name, value in before.items():
			if value is UNSET:
				delattr(frappe.local, name)
			else:
				setattr(frappe.local, name, value)


def read_public(doctype: str, names: list, fieldnames: tuple, language: str) -> dict[tuple, Text]:
	"""{(name, field): Text} a visitor may read. The theme's own reading also shows an administrator what waits for a
	review, and the feed is built once for everyone."""
	engine = theme_content.get_engine()
	names = [name for name in dict.fromkeys(names) if name]
	if not engine or not names:
		return {}
	publication = (engine.site_languages().get(language) or {}).get("publication") or engine.PUBLISH_AT_ONCE
	found = {}
	for row in frappe.get_all(
		engine.DOCTYPE,
		filters={
			"ref_doctype": doctype,
			"ref_name": ["in", names],
			"fieldname": ["in", list(fieldnames)],
			"language": language,
			"row_name": "",
		},
		fields=["ref_name", "fieldname", "text", "status", "origin"],
	):
		person = row.status in engine.HUMAN_STATUSES or row.origin == "Human"
		machine = row.status in engine.MACHINE_STATUSES and publication == engine.PUBLISH_AT_ONCE
		if (row.text or "").strip() and (person or machine):
			found[(row.ref_name, row.fieldname)] = Text(row.text, person)
	return found


def get_product_texts(sources: dict[str, tuple[str, str]], language: str) -> dict[str, ProductTexts]:
	"""{product: its title and description in `language`} of the products whose page is fully translated.
	`sources` is {product: (its long page text, its item's description when that says more than its name)}."""
	# A failure of the theme is raised: Google keeps the feed it has, where an empty one takes every product off.
	engine = theme_content.get_engine()
	items = theme_content.get_website_items(list(sources))
	if not engine or not items:
		return {}
	translated = engine.translated_documents("Website Item", list(items.values())).get(language, set())
	page = read_public("Website Item", list(items.values()), (NAME, LONG, SHORT), language)
	own = read_public("Item", list(items), ("description",), language)
	texts = {}
	for style, website_item in items.items():
		title = page.get((website_item, NAME))
		if website_item not in translated or not title:
			continue
		source_long, source_description = sources[style]
		# The one text the page shows as its description (catalog.get_long_text): it must not be left in the source's.
		if source_long:
			description = page.get((website_item, LONG))
		elif source_description:
			description = own.get((style, "description"))
		else:
			description = page.get((website_item, LONG)) or page.get((website_item, SHORT))
		if description or not (source_long or source_description):
			texts[style] = ProductTexts(title, description)
	return texts


def get_machine_written(item_styles: list) -> set[str]:
	"""The products whose long text, in the shop's own language, the merchant had a model write."""
	if not frappe.db.exists("DocType", "Website Item"):
		return set()
	if not frappe.get_meta("Website Item").has_field("description_ai_assisted"):
		return set()
	items = theme_content.get_website_items(item_styles)
	written = set(
		frappe.get_all(
			"Website Item",
			filters={"name": ["in", list(items.values())], "description_ai_assisted": 1},
			pluck="name",
		)
	)
	return {style for style, website_item in items.items() if website_item in written}


def get_missing(language: str, report: dict) -> dict:
	"""What keeps the feed of `language` from being ready: Google wants the whole journey in the language, not only the
	product. Empty when nothing does."""
	missing = {
		"nothing_sent": not report["sent"],
		"products": report["left_out"].get(NOT_TRANSLATED, 0),
		"shop_texts": not os.path.exists(frappe.get_app_path("commera", "locale", f"{language}.po")),
		"legal_pages": get_untranslated_legal_pages(language),
	}
	return {what: value for what, value in missing.items() if value}


def get_untranslated_legal_pages(language: str) -> list[str]:
	"""The addresses of the site's legal pages (terms, privacy, shipping, returns) not translated yet."""
	engine = theme_content.get_engine()
	if not engine or "builder" not in frappe.get_installed_apps():
		return []
	from builder.hf_utils.header_footer import LEGAL_FOOTER_ROUTES

	meta = frappe.get_meta("Builder Page")
	legal = [["route", "in", list(LEGAL_FOOTER_ROUTES)]]
	if meta.has_field("page_nature"):
		legal.append(["page_nature", "=", "Legal"])
	fields = ["name", "route"]
	if per_site := meta.has_field("neo_website_profile"):
		fields.append("neo_website_profile")
	pages = frappe.get_all("Builder Page", filters={"published": 1}, or_filters=legal, fields=fields)
	if per_site:
		profile = getattr(frappe.local, "website_profile", None)
		pages = [page for page in pages if page.neo_website_profile in (None, "", profile)]
	done = engine.translated_documents("Builder Page", [page.name for page in pages]).get(language, set())
	return sorted({page.route for page in pages if page.name not in done})
