# //// Neoffice — added file (no upstream equivalent)
"""The picture, the text and the Google texts at the top of a category's page, for the dashboard's Categories page."""

from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cstr, get_url

from commera import neo_seo
from commera.catalog.media import parse_image_urls
from commera.discovery import seo
from commera.webshop_catalog import category_pages, category_texts, listing


@frappe.whitelist()
@frappe.read_only()
def get_category_page(category: str) -> dict:
	return read_page(get_category(category, "read"))


@frappe.whitelist(methods=["POST"])
def save_category_page(
	category: str,
	image: str | None = None,
	text: str | None = None,
	html: str | None = None,
	seo_title: str | None = None,
	seo_description: str | None = None,
) -> dict:
	"""Writes what was sent; an empty value takes it away. `text` is plain, `html` keeps a formatted text formatted."""
	doc = get_category(category, "write")
	if changes := get_changes(doc, image, text, html, seo_title, seo_description):
		doc.update(changes)
		doc.save()
	return read_page(doc)


def get_changes(doc, image, text, html, seo_title, seo_description) -> dict:
	"""What was sent and is not there yet, cleaned: of a category, and of a brand (brand_page.py)."""
	if text is not None and html is not None:
		frappe.throw(_("Send the text once: plain or formatted."))
	if text is not None:
		html = category_texts.to_html(text)
	elif html is not None and not category_texts.to_text(html):
		html = ""  # an editor left empty still holds its empty paragraph
	if image and image != doc.image:
		parse_image_urls([image])
	sent = {
		"image": image,
		"description": html,
		"seo_title": seo_title if seo_title is None else category_texts.to_plain(seo_title),
		"seo_description": seo_description
		if seo_description is None
		else category_texts.to_plain(seo_description),
	}
	changes = {
		field: value for field, value in sent.items() if value is not None and value != cstr(doc.get(field))
	}
	if unknown := [field for field in changes if not doc.meta.has_field(field)]:
		frappe.throw(_("This site has no field for: {0}").format(", ".join(unknown)))
	return changes


def get_category(category: str, ptype: str):
	doc = frappe.get_doc(category_texts.GROUP, cstr(category))
	doc.check_permission(ptype)
	if doc.name in category_pages.get_holders():
		frappe.throw(_("{0} only holds categories: it has no page.").format(doc.name))
	return doc


def read_page(doc) -> dict:
	handle = get_handle(doc.name)
	return {
		**read_texts(doc, doc.get("custom_displayname") or doc.name),
		"has_slides": has_slides(handle),
		"handle": handle or frappe.scrub(doc.name),
		"address": f"/products?category={quote(handle, safe='')}" if handle else "",
		"can_write": bool(doc.has_permission("write")),
	}


def read_texts(doc, title: str) -> dict:
	html = cstr(doc.get("description"))
	return {
		"name": doc.name,
		"title": title,
		"image": doc.image or "",
		"text": category_texts.to_text(html),
		"html": category_texts.unwrap(html),
		"is_formatted": category_texts.is_formatted(html),
		"seo_title": category_texts.to_plain(doc.get("seo_title")),
		"seo_description": category_texts.to_plain(doc.get("seo_description")),
		# What Google is told when the merchant wrote neither a description nor a text.
		"default_description": neo_seo.get_default_category_description(title),
		"site": {"name": seo.get_store_name(), "address": get_url()},
	}


def get_handle(group: str) -> str | None:
	"""The address of the category's page; None while a visitor has none to open (switched off, or nothing filed under it)."""
	nodes = category_pages.sorted_nodes(category_pages.get_tree())
	return next((node["handle"] for node in nodes if node["group"] == group), None)


def has_slides(handle: str | None) -> bool:
	collection = handle and frappe.db.get_value(listing.COLLECTION, {"route_slug": handle}, "name")
	return bool(collection and listing.get_collection_slides(collection))
