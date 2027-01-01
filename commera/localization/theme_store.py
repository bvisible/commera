# //// Neoffice — added file (no upstream equivalent)
"""The Neoffice theme's translations as the shop's store (Translations page, search, caches): one system per instance.
Without the theme, the shop keeps its own store (Commera Content Translation)."""

from collections import defaultdict
from dataclasses import dataclass, replace
from itertools import batched

import frappe
from frappe import _

from commera.localization import theme_content
from commera.localization.content import CURRENT, MISSING, OUTDATED, SHOP_WIDE
from commera.localization.languages import StorefrontLanguages
from commera.localization.resources import (
	BATCH_SIZE,
	DoctypeResource,
	TranslatableResource,
	TranslationEntry,
	get_translatable_resource,
	get_translatable_resources,
)
from commera.webshop_catalog import shop_sheet

# What the theme's store holds. Menus, info pages and the footer are not in it: listed here, they would be written
# where no page reads them.
STORED_TYPES = ("product", "collection", "shop", "theme_section")
SETTINGS = "Commera Settings"
SHOP_THEME = "Shop Theme"
# A product field of the shop and the Website Item field the theme translates for it. The description is
# the Website Item's only where the item holds a long text: else the page shows the item's own (get_product_targets).
PRODUCT_FIELDS = {**theme_content.PRODUCT_FIELDS, "description": "web_long_description"}
# The states of a theme row whose text a page may show.
VISIBLE = ("Machine", "Reviewed", "Edited", "Stale")


def get_store():
	"""`neoffice_theme.translation.shop`, or None without the theme."""
	try:
		from neoffice_theme.translation import shop
	except ImportError:
		return None
	return shop


def mark_changed(website_items: list) -> None:
	"""A text written straight on a Website Item has no save to tell the theme, which then renews its translations."""
	try:
		from neoffice_theme.translation.changes import mark
	except ImportError:
		return
	for name in website_items:
		mark("Website Item", name)


def is_active() -> bool:
	"""Whether the theme holds the shop's translations: it is there, and the shop speaks no language of its own that
	the theme does not. A shop set up with Commera's languages before the theme keeps its own screen."""
	store = get_store()
	if store is None:
		return False
	own = StorefrontLanguages.load()
	theirs = {row["code"] for row in store.languages()}
	return all(language.code in theirs for language in own.configured if language != own.default)


def get_languages() -> StorefrontLanguages:
	"""The languages the Translations page offers: the theme's (its sites' and the company's) when it holds them."""
	own = StorefrontLanguages.load()
	if not is_active():
		return own
	rows = [(row["code"], row["published"]) for row in get_store().languages()]
	return StorefrontLanguages(own.default.code, rows)


def get_resources() -> list[TranslatableResource]:
	resources = get_translatable_resources()
	if not is_active():
		return resources
	return [
		ThemeStoreResource(type=resource.type, label=resource.label, base=resource)
		for resource in resources
		if resource.type in STORED_TYPES
	]


def get_resource(resource_type: str) -> TranslatableResource:
	if not is_active():
		return get_translatable_resource(resource_type)
	resource = next((item for item in get_resources() if item.type == resource_type), None)
	if not resource:
		frappe.throw(_("{0} is not a translatable resource.").format(resource_type), frappe.DoesNotExistError)
	return resource


@dataclass(frozen=True)
class ThemeStoreResource(TranslatableResource):
	"""A resource of the shop read and written in the theme's store. `base` lists its records and their source."""

	base: TranslatableResource = None

	def scan(self, language, filters, after, batch_size=BATCH_SIZE):
		sources = self.theme_sources()
		for batch in batched(self.base.scan(language, filters, after, batch_size), batch_size):
			targets = self.get_targets([entry for entry, _key in batch])
			rows = read_rows(targets.values(), language)
			# What was translated is the source to show: a product's texts are columns of other records.
			shown = read_sources(targets) if self.type == "product" else sources
			for entry, key in batch:
				if not (target := targets.get((entry.name, entry.field))):
					continue
				# A theme's own text is translated from the shop's language, not from the English it ships with.
				entry = replace(entry, source=shown.get((entry.name, entry.field), entry.source))
				yield self.from_store(entry, rows.get(target)), key

	def theme_sources(self) -> dict:
		if self.type != "theme_section" or not (theme := self.get_theme()):
			return {}
		from commera.localization.theme_units import units_of

		return {(unit["row_name"], unit["fieldname"]): unit["text"] for unit in units_of(theme)}

	def get_theme(self) -> str | None:
		from commera.shop_themes.doctype.shop_theme.shop_theme import resolve_active_theme

		return self.base.theme or resolve_active_theme()

	def get_targets(self, entries: list[TranslationEntry]) -> dict:
		"""{(name, field): (doctype, name, row name, field name)} of the theme's row of each entry. An entry the
		theme has no row for has none, and is not offered."""
		if self.type == "product":
			return get_product_targets(entries)
		if self.type == "collection":
			categories = get_published_categories([e.source for e in entries if e.field == "title"])
			return {
				(entry.name, entry.field): ("Item Group", entry.source, "", "name")
				if entry.field == "title" and entry.source in categories
				else ("Commera Collection", entry.name, "", entry.field)
				for entry in entries
			}
		if self.type == "shop":
			return {(entry.name, entry.field): (SETTINGS, SETTINGS, "", entry.field) for entry in entries}
		theme = self.get_theme()
		return {(entry.name, entry.field): (SHOP_THEME, theme, entry.name, entry.field) for entry in entries}

	def from_store(self, entry: TranslationEntry, row) -> TranslationEntry:
		text = (row or {}).get("text") or ""
		if not text:
			status = CURRENT if row and row.get("status") == "Skipped" else MISSING
		else:
			status = OUTDATED if row.get("status") in ("Stale", "Pending") else CURRENT
		return replace(entry, value=text, status=status, market=SHOP_WIDE)

	def get_field_kinds(self):
		return self.base.get_field_kinds()

	def get_record_titles(self, names):
		if isinstance(self.base, DoctypeResource):
			from commera.localization.translation_items import get_titles

			return get_titles(self.base, names)
		return self.base.get_record_titles(names)

	def exists(self, name, field):
		return self.base.exists(name, field)

	def check_write_permission(self, saving):
		self.base.check_write_permission(saving)

	def save_translation(self, name, field, language, value, market):
		filters = {"name": name, "field": field}
		entry = next((entry for entry, _key in self.base.scan(language, filters, None)), None)
		if entry is None:
			if not value:
				return
			frappe.throw(_("The translation record or field does not exist."), frappe.DoesNotExistError)
		target = self.get_targets([entry]).get((name, field))
		if not target:
			frappe.throw(
				_("Publish this product as a Website Item to translate it."), frappe.DoesNotExistError
			)
		ref_doctype, ref_name, row_name, fieldname = target
		get_store().save(ref_doctype, ref_name, fieldname, language, value, row_name=row_name)


def get_product_targets(entries: list[TranslationEntry]) -> dict:
	"""The row behind each product text a page shows: the Website Item's name and search texts; for the
	description, the Website Item's long text where the page has one, else the item's own."""
	styles = dict(
		frappe.get_all(
			"Style Attribute Variant",
			filters={"name": ["in", [entry.name for entry in entries]]},
			fields=["name", "item_style"],
			as_list=True,
		)
	)
	items = theme_content.get_website_items(list(styles.values()))
	long_items = set(shop_sheet.get_long_texts(styles.values()))
	web_long = get_holding("Website Item", list(items.values()), PRODUCT_FIELDS["description"])
	targets = {}
	for entry in entries:
		style = styles.get(entry.name)
		if not style or entry.field not in PRODUCT_FIELDS:
			continue
		if entry.field == "description" and style not in long_items:
			targets[(entry.name, entry.field)] = ("Item", style, "", "description")
		elif style in items and (entry.field != "description" or items[style] in web_long):
			targets[(entry.name, entry.field)] = (
				"Website Item",
				items[style],
				"",
				PRODUCT_FIELDS[entry.field],
			)
	return targets


def get_holding(doctype: str, names: list, fieldname: str) -> set:
	"""The records among `names` whose `fieldname` holds a text."""
	if not names:
		return set()
	filters = {"name": ["in", names], fieldname: ["is", "set"]}
	return set(frappe.get_all(doctype, filters=filters, pluck="name"))


def read_sources(targets: dict) -> dict:
	"""{(name, field): text} of the column behind each target, where it holds one."""
	wanted = defaultdict(lambda: (set(), set()))
	for doctype, name, _row_name, fieldname in targets.values():
		wanted[doctype][0].add(name)
		wanted[doctype][1].add(fieldname)
	found = {}
	for doctype, (names, fields) in wanted.items():
		filters = {"name": ["in", sorted(names)]}
		for record in frappe.get_all(doctype, filters=filters, fields=["name", *sorted(fields)]):
			found.update({(doctype, record.name, field): record.get(field) for field in fields})
	return {
		key: found[(doctype, name, fieldname)]
		for key, (doctype, name, _row_name, fieldname) in targets.items()
		if found.get((doctype, name, fieldname))
	}


def read_rows(targets, language: str) -> dict:
	"""{(doctype, name, row name, field name): row} of the theme's rows for some targets, one read per document type."""
	wanted = defaultdict(set)
	for doctype, name, _row_name, _fieldname in targets:
		wanted[doctype].add(name)
	store = get_store()
	found = {}
	for doctype, names in wanted.items():
		for (name, row_name, fieldname), row in store.rows(doctype, sorted(names), language).items():
			found[(doctype, name, row_name, fieldname)] = row
	return found


def get_published_categories(titles: list) -> set:
	"""The titles that are also a category the site publishes: the theme translates them once, as the category."""
	titles = [title for title in titles if title]
	if not titles or not frappe.get_meta("Item Group").has_field("show_in_website"):
		return set()
	return set(
		frappe.get_all("Item Group", filters={"name": ["in", titles], "show_in_website": 1}, pluck="name")
	)


def add_search_titles(doctype: str, records: list, titles: dict):
	"""Add to `titles` ({name: {language: title}}) what the theme holds in its published languages."""
	store = get_store()
	if store is None or not records:
		return
	codes = [row["code"] for row in store.languages() if row["published"]]
	if not codes:
		return
	if doctype == "Style Attribute Variant":
		styles = {record.name: theme_content.get_item_style(record) for record in records}
		items = theme_content.get_website_items(list(styles.values()))
		targets = {
			name: ("Website Item", items[style], "", "web_item_name")
			for name, style in styles.items()
			if style in items
		}
		title_field = "display_name"
	elif doctype == "Commera Collection":
		categories = get_published_categories([record.get("title") for record in records])
		targets = {
			record.name: ("Item Group", record.title, "", "name")
			if record.get("title") in categories
			else ("Commera Collection", record.name, "", "title")
			for record in records
		}
		title_field = "title"
	else:
		return
	for code in codes:
		rows = read_rows(targets.values(), code)
		for record in records:
			row = rows.get(targets.get(record.name))
			text = (row or {}).get("text")
			if text and row.get("status") in VISIBLE and text != record.get(title_field):
				titles[record.name][code] = text


def matching_products(word: str) -> list[str]:
	"""The products whose name holds `word` in the language of the theme's address."""
	language = theme_content.get_language()
	store = get_store()
	if not language or store is None or not word:
		return []
	return get_products_of_website_items(store.matching("Website Item", "web_item_name", language, word))


def get_products_of_website_items(website_items: list) -> list[str]:
	from commera.webshop_catalog.website_items import has_website_items

	# The translations of a webshop taken off the site stay behind it: they name no product any more.
	if not website_items or not has_website_items():
		return []
	codes = frappe.get_all("Website Item", filters={"name": ["in", list(website_items)]}, pluck="item_code")
	templates = frappe.get_all("Item", filters={"name": ["in", codes]}, pluck="variant_of")
	styles = sorted({*codes, *(template for template in templates if template)})
	return frappe.get_all("Style Attribute Variant", filters={"item_style": ["in", styles]}, pluck="name")


def translation_changed(doc, method=None):
	"""Content Translation (the theme's store) on_update and on_trash: refresh what shows the text."""
	from commera.search.sync import enqueue_upsert
	from commera.storefront import cache as storefront_cache

	if doc.ref_doctype == "Commera Collection":
		storefront_cache.bump_catalog_and_shop()
		enqueue_upsert("Commera Collection", doc.ref_name)
	elif doc.ref_doctype == SETTINGS:
		storefront_cache.bump_shop()
	elif doc.ref_doctype == SHOP_THEME:
		storefront_cache.bump_theme()
	elif doc.ref_doctype == "Item" and doc.fieldname == "description":
		storefront_cache.bump_catalog()
	elif doc.ref_doctype == "Item Group" and doc.fieldname == "name":
		storefront_cache.bump_catalog_and_shop()
		for name in frappe.get_all("Commera Collection", filters={"title": doc.ref_name}, pluck="name"):
			enqueue_upsert("Commera Collection", name)
	elif doc.ref_doctype == "Item Group":
		storefront_cache.bump_catalog_and_shop()  # the text of a category's page (webshop_catalog/category_texts.py)
	elif doc.ref_doctype == "Website Item":
		storefront_cache.bump_catalog()
		if doc.fieldname == "web_item_name":
			for name in get_products_of_website_items([doc.ref_name]):
				enqueue_upsert("Style Attribute Variant", name)
