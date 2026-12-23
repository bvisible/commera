# //// Neoffice — added file (no upstream equivalent)
"""The photos and films of a product, as its seller sets them: the words of a photo, the point a crop keeps, one photo put
in the place of another, and the films of the gallery. The Website Items follow through the page's save (website_items.py)."""

import mimetypes

import frappe
from frappe import _
from frappe.utils import cstr

from commera.catalog.media import parse_image_urls
from commera.sdk.format import image_url
from commera.webshop_catalog import content, listing, website_items

PAGE = "Style Attribute Variant"
IMAGE = "Website Slideshow Item"
CENTRE = "Center"
# The width a phone asks for most (product_page.PHONE_WIDTHS).
PHONE_WIDTH = 960
MAX_WORDS = 500


# Photos


def read_photos(pages: list) -> dict[str, dict]:
	"""{page: {"focus": the point its crops keep, "photos": [its photos, the cover first]}}"""
	if not pages:
		return {}
	has_words = frappe.get_meta(IMAGE).has_field("image_alt")
	fields = ["parent", "image", *(["image_alt"] if has_words else [])]
	filters = {"parent": ["in", pages], "parenttype": PAGE}
	focus = {}
	if listing.has_field(PAGE, listing.FOCUS_FIELD):
		rows = frappe.get_all(
			PAGE, filters={"name": ["in", pages]}, fields=["name", listing.FOCUS_FIELD], as_list=True
		)
		focus = dict(rows)
	media = {page: {"focus": focus.get(page) or CENTRE, "photos": []} for page in pages}
	for row in frappe.get_all(IMAGE, filters=filters, fields=fields, order_by="idx asc"):
		if row.image:
			media[row.parent]["photos"].append(
				{
					"image": row.image,
					"description": row.get("image_alt") or "",
					"phone": image_url(row.image, PHONE_WIDTH),
				}
			)
	return media


def save_photo(
	page: str, image: str, description: str | None, focus: str | None, replaced_by: str | None
) -> dict:
	"""None leaves a value as it is. The point to keep belongs to the page: it is the cover's."""
	doc = frappe.get_doc(PAGE, page)
	doc.check_permission("write")
	row = next((row for row in doc.images if row.image == image), None)
	if not row:
		frappe.throw(_("Image not found on this variant: {0}").format(image), frappe.DoesNotExistError)
	if description is not None and row.meta.has_field("image_alt"):
		row.image_alt = " ".join(cstr(description).split())[:MAX_WORDS]
	if focus is not None and doc.meta.has_field(listing.FOCUS_FIELD):
		if focus not in listing.FOCUS_POSITIONS:
			frappe.throw(_("Choose the point to keep among the nine shown."))
		doc.set(listing.FOCUS_FIELD, focus)
	if replaced_by and replaced_by != image:
		parse_image_urls([replaced_by])
		if any(other.image == replaced_by for other in doc.images):
			frappe.throw(_("This product already has this photo."))
		row.image = replaced_by
	doc.save()
	if replaced_by and replaced_by != image:
		doc.attach_added_images([replaced_by])
	return read_photos([page])[page]


# Films


def read_videos(item) -> list[dict]:
	return [
		{"title": row.title or "", "url": row.url or row.file or "", "poster": row.poster or ""}
		for row in item.get(content.BLOCKS_FIELD) or []
		if row.block_type == "Video"
	]


def as_blocks(rows: list) -> list[dict]:
	"""The films as the product's blocks: a file of the shop, or an address on the web."""
	blocks = []
	for row in rows:
		url, poster = cstr(row.get("url")).strip(), cstr(row.get("poster")).strip()
		if not url and not poster and not cstr(row.get("title")).strip():
			continue
		if not content.as_public_address(url):
			frappe.throw(_("Give the address of the video, or choose a file."))
		is_file = url.startswith("/files/")
		if is_file and not frappe.db.exists("File", {"file_url": url, "is_private": 0}):
			frappe.throw(_("This video is not available. Upload it again."))
		if is_file and not (mimetypes.guess_type(url)[0] or "").startswith("video/"):
			frappe.throw(_("{0} is not a video.").format(url.rsplit("/", 1)[-1]))
		if poster:
			parse_image_urls([poster])
		blocks.append(
			{
				"block_type": "Video",
				"title": cstr(row.get("title")).strip(),
				"url": "" if is_file else url,
				"file": url if is_file else "",
				"poster": poster,
			}
		)
	return blocks


def delete_slideshows(pages: list) -> None:
	"""A product leaves with the slideshows its photos were copied to."""
	for page in pages:
		if frappe.db.exists(website_items.SLIDESHOW, page):
			frappe.delete_doc(website_items.SLIDESHOW, page, ignore_permissions=True)
