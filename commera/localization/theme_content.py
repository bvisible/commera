# //// Neoffice — added file (no upstream equivalent)
"""The Neoffice theme's content translations of a Website Item, a Brand and an Item Group. Without the theme,
a language or on a failure, nothing changes."""

import frappe

# The Style Attribute Variant field the shop shows, and the Website Item field that says it in another language.
PRODUCT_FIELDS = {
	"display_name": "web_item_name",
	"meta_title": "seo_title",
	"meta_description": "seo_description",
}
# What a product page shows besides: the long text replaces the page's, the short one sits under the title.
PAGE_TEXT_FIELDS = {"description": "web_long_description", "short_description": "short_description"}
FAILED_FLAG = "commera_theme_content_failed"


def get_engine():
	"""`neoffice_theme.localized`, or None: no theme here, a localization pinned for an editor preview (it
	renders a language of Commera, not the visitor's), or the theme already failed in this request."""
	if frappe.local.cache.get(FAILED_FLAG):
		return None
	from commera.localization.resolver import get_pinned_localization

	if get_pinned_localization():
		return None
	try:
		from neoffice_theme import localized
	except ImportError:
		return None
	return localized


def report_failure(title: str):
	"""One log line a request, then the theme is left alone for the rest of it."""
	frappe.local.cache[FAILED_FLAG] = True
	frappe.log_error(title, frappe.get_traceback())


def get_language() -> str | None:
	"""The additional language the theme reads from the address of this request, or None for the shop's own."""
	engine = get_engine()
	if engine is None:
		return None
	try:
		return engine.content_language() or None
	except Exception:  # a failure of the theme costs the translation, never the page
		report_failure("Theme content: language resolution failed")
		return None


def get_feed_language() -> str:
	"""The language the product feed speaks: the website profile's when its address has one, else the shop's own."""
	from commera.localization.resolver import get_localization

	return get_language() or get_localization().language.code


def page_url(path: str) -> str:
	"""`path` in the language of the feed. A language of the website profile has its prefix too: a German feed links German
	pages."""
	from commera.localization.urls import url

	link = url(path)
	language = get_language()
	return f"/{language}{'' if link == '/' else link}" if language else link


def get_profile_page_language() -> str | None:
	"""What a page tells its calls (`frappe-call-script.html`), whose address has no prefix. Named for the templates."""
	return get_language()


def is_profile_language(code: str) -> bool:
	"""Whether `code` is an additional language of the website profile, which Commera does not list as its own."""
	engine = get_engine()
	if engine is None:
		return False
	try:
		return code in engine.site_languages()
	except Exception:
		report_failure("Theme content: the languages of the site could not be read")
		return False


def get_cache_suffix() -> str:
	"""Append to the key of any cache that holds localized text. Empty in the shop's own language and without the theme."""
	engine = get_engine()
	if engine is None:
		return ""
	try:
		return engine.cache_suffix() or ""
	except Exception:  # see get_language
		report_failure("Theme content: cache suffix failed")
		return ""


def read(doctype: str, names: list, fieldnames: list) -> dict:
	"""{(name, fieldname): text} of what the theme holds, and a visitor may read, in the language of the request."""
	language = get_language()
	names = [name for name in dict.fromkeys(names) if name]
	if not language or not names or not fieldnames:
		return {}
	try:
		found = get_engine().get_translations(doctype, names, list(fieldnames), language)
	except Exception:  # see get_language
		report_failure("Theme content: reading translations failed")
		return {}
	return {(name, fieldname): text for (name, _row, fieldname), text in found.items() if text}


def get_labels(doctype: str, names: list) -> dict[str, str]:
	"""{name: its translated name} for the records (an item group, a brand) whose name is their label. Only
	a name that differs is returned. Never hand a label back to a lookup by name."""
	found = read(doctype, names, ["name"])
	return {name: text for (name, _fieldname), text in found.items() if text != name}


def get_website_items(item_styles: list) -> dict[str, str]:
	"""{product: the published Website Item it follows}: its own, else its first published variant's. The rule of
	`migration.get_website_rows`, so a page reads the translations of the Website Item it was built from."""
	styles = [style for style in dict.fromkeys(item_styles) if style]
	if not styles or not frappe.db.exists("DocType", "Website Item"):
		return {}
	variants = dict(
		frappe.get_all(
			"Item", filters={"variant_of": ["in", styles]}, fields=["name", "variant_of"], as_list=True
		)
	)
	published = dict(
		frappe.get_all(
			"Website Item",
			filters={"item_code": ["in", [*styles, *variants]], "published": 1},
			fields=["item_code", "name"],
			order_by="name desc",
			as_list=True,
		)
	)
	items = {}
	for style in styles:
		own = published.get(style)
		sizes = sorted(
			published[code] for code, parent in variants.items() if parent == style and code in published
		)
		if found := own or next(iter(sizes), None):
			items[style] = found
	return items


def get_product_texts(item_styles: list, fields: tuple | list) -> dict[str, dict[str, str]]:
	"""{product: {field: text}}: the name and the search engine texts of a product's pages, in the language of
	the request. A field with no readable translation is not in the answer."""
	wanted = {field: PRODUCT_FIELDS[field] for field in fields if field in PRODUCT_FIELDS}
	if not wanted or not get_language():
		return {}
	items = get_website_items(item_styles)
	found = read("Website Item", list(items.values()), list(wanted.values()))
	texts = {}
	for style, website_item in items.items():
		values = {
			field: found[(website_item, source)]
			for field, source in wanted.items()
			if (website_item, source) in found
		}
		if values:
			texts[style] = values
	return texts


def localize_products(rows: list, shown: list[dict], fields: tuple | list) -> list[dict]:
	"""`shown` (each row's translated `fields`, in row order) with the theme's text where the theme has one.
	A row is a Style Attribute Variant, as a dict, a document or a card; one without its product is looked up."""
	if not get_language():
		return shown
	styles = [get_item_style(row) for row in rows]
	texts = get_product_texts(styles, fields)
	for style, values in zip(styles, shown, strict=True):
		values.update(texts.get(style, {}))
	return shown


def get_item_style(row) -> str | None:
	"""The product of a page row; a row that does not carry it is read from its page."""
	if style := row.get("item_style"):
		return style
	return (
		frappe.db.get_value("Style Attribute Variant", row.get("name"), "item_style")
		if row.get("name")
		else None
	)


def get_page_texts(item_style: str) -> dict[str, str]:
	"""The long and the short text of a product's Website Item in the language of the request: what its page shows
	in place of the item's description and under its title (PAGE_TEXT_FIELDS)."""
	if not get_language():
		return {}
	website_item = get_website_items([item_style]).get(item_style)
	if not website_item:
		return {}
	found = read("Website Item", [website_item], list(PAGE_TEXT_FIELDS.values()))
	return {
		field: found[(website_item, source)]
		for field, source in PAGE_TEXT_FIELDS.items()
		if (website_item, source) in found
	}


def get_short_texts(item_styles: list) -> dict[str, str]:
	"""{product: the short text under its title} in the language of the request, for the cards of a list."""
	return read_page_text(item_styles, "short_description")


def get_long_texts(item_styles: list) -> dict[str, str]:
	"""{product: the text its page shows in place of the item's} in the language of the request, for the same cards."""
	return read_page_text(item_styles, "description")


def read_page_text(item_styles: list, field: str) -> dict[str, str]:
	if not get_language() or not item_styles:
		return {}
	items, source = get_website_items(item_styles), PAGE_TEXT_FIELDS[field]
	found = read("Website Item", list(items.values()), [source])
	return {style: found[(name, source)] for style, name in items.items() if (name, source) in found}


def get_item_description(item_code: str) -> str | None:
	"""The item's description in the language of the request: what a page with no long text shows."""
	return read("Item", [item_code], ["description"]).get((item_code, "description"))


def localize_cards(cards: list[dict]) -> list[dict]:
	"""The brand and the item group a card prints, in the language of the request. A filter keeps the stored
	name: only the card's own copy changes."""
	if not cards or not get_language():
		return cards
	for key, doctype in (("vendor", "Brand"), ("product_type", "Item Group")):
		labels = get_labels(doctype, [card.get(key) for card in cards])
		for card in cards:
			if card.get(key) in labels:
				card[key] = labels[card[key]]
	return cards
