# //// Neoffice — added file (no upstream equivalent)
"""The picture, the text and the search engine texts of a category's page. They live on the Item Group, in the fields the
old shop used: what it held shows here without a copy, and there is one place to change it."""

import re
from html import escape, unescape

import frappe
from frappe.utils import cstr, strip_html_tags
from frappe.utils.html_utils import sanitize_html

from commera.localization import theme_content

GROUP = "Item Group"
# `image` is ERPNext's; the others are the old shop's, or ours on a site that never had it (fields.py, "category_page").
TEXT_FIELDS = ("description", "seo_title", "seo_description")
# Quill's own wrapper, which says nothing of the text.
EDITOR_WRAPPER = re.compile(r'^\s*<div class="ql-editor[^"]*">(.*)</div>\s*$', re.DOTALL)
# The sanitizer drops their tags and keeps what is between as words.
CODE = re.compile(r"<(script|style)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
# Anything but bare paragraphs and line breaks: a plain text box would lose it.
FORMATTING = re.compile(r"<(?!/?(?:p|div)>|br\s*/?>)[a-z/]", re.IGNORECASE)
PARAGRAPH_END = re.compile(r"</(?:p|div|li|h[1-6]|blockquote|tr)>", re.IGNORECASE)


def get_text_fields() -> list[str]:
	meta = frappe.get_meta(GROUP)
	return [field for field in TEXT_FIELDS if meta.has_field(field)]


def get_page_texts(groups: list) -> dict[str, dict]:
	"""{category: {image, text, html, seo_title, seo_description}}, in the language of the theme's address."""
	groups = [group for group in dict.fromkeys(groups) if group]
	if not groups:
		return {}
	fields = get_text_fields()
	rows = frappe.get_all(GROUP, filters={"name": ["in", groups]}, fields=["name", "image", *fields])
	filled = [row.name for row in rows if any(row.get(field) for field in fields)]
	translated = theme_content.read(GROUP, filled, fields) if filled else {}
	return {row.name: get_shape(row, translated) for row in rows}


def get_shape(row, translated: dict) -> dict:
	values = {
		field: cstr(translated.get((row.name, field)) or row.get(field)).strip() for field in TEXT_FIELDS
	}
	text = to_text(values["description"])
	return {
		"image": get_public_image(row.image),
		"text": text,
		"html": get_safe_html(values["description"]) if text else "",
		"seo_title": to_plain(values["seo_title"]),
		"seo_description": to_plain(values["seo_description"]),
	}


def get_public_image(image: str | None) -> str | None:
	"""A visitor cannot fetch a private file: its picture would be broken."""
	return image if image and "/private/" not in image else None


def dress(collection: dict, page: dict | None) -> dict:
	"""Put the category's own picture and texts on the shape of its page; a category that has none is left as it was."""
	if not page:
		return collection
	if page["image"]:
		# `banner` is drawn at the top of the page; `image` also stands for the category elsewhere (tiles, share card).
		collection["image"] = collection["banner"] = page["image"]
	if page["text"]:
		collection["description"] = page["text"]
		collection["description_html"] = page["html"]
	seo = collection["seo"]
	if page["seo_title"]:
		seo.update(title=with_store_name(page["seo_title"]), custom_title=True)
	seo["description"] = page["seo_description"] or seo["description"] or one_line(page["text"])
	return collection


def with_store_name(title: str) -> str:
	"""The old shop's rule: the store's name after the title, unless the merchant wrote it in."""
	from commera.discovery.seo import (
		get_store_name,  # it reads the listing, whose module is read by the catalogue
	)

	store = cstr(get_store_name()).strip()
	return title if not store or store.casefold() in title.casefold() else f"{title} | {store}"


def unwrap(html: str | None) -> str:
	html = CODE.sub("", cstr(html)).strip()
	wrapped = EDITOR_WRAPPER.match(html)
	return wrapped.group(1).strip() if wrapped else html


def get_safe_html(html: str) -> str:
	"""Sanitized on read: a text written straight to the database never met the save-time sanitizer."""
	return sanitize_html(unwrap(html), always_sanitize=True)


def is_formatted(html: str | None) -> bool:
	return bool(FORMATTING.search(unwrap(html)))


def to_text(html: str | None) -> str:
	"""The words, with the paragraphs apart and the line breaks kept."""
	html = re.sub(r"\s*\n\s*", " ", unwrap(html)) if "<" in cstr(html) else cstr(html)
	html = re.sub(r"<br\s*/?>", "\n", html, flags=re.IGNORECASE)
	html = PARAGRAPH_END.sub("\n\n", html)
	lines = [" ".join(line.split()) for line in unescape(strip_html_tags(html)).split("\n")]
	return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def to_plain(words: str | None) -> str:
	"""The words for Google. Frappe escapes the "&" of a field that holds a tag: without tags, it stays as typed."""
	return unescape(strip_html_tags(cstr(words))).strip()


def to_html(text: str | None) -> str:
	paragraphs = [
		part.strip() for part in re.split(r"\n\s*\n", cstr(text).replace("\r\n", "\n")) if part.strip()
	]
	return "".join("<p>{}</p>".format(escape(part, quote=False).replace("\n", "<br>")) for part in paragraphs)


def one_line(text: str) -> str:
	return " ".join(text.split())
