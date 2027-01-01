# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import mimetypes
import os  # //// Neoffice — see is_picture

import frappe
from frappe import _
from frappe.utils import create_batch
from PIL import Image  # //// Neoffice — see is_picture

from commera.commera.doctype.commera_settings.editor_input import parse_list
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE


def parse_image_urls(file_urls: list | str) -> list[str]:
	"""The URLs a product photo can use: well-formed, on the server, public, and not another kind of file."""
	file_urls = parse_list(file_urls)
	if not all(isinstance(file_url, str) for file_url in file_urls):
		frappe.throw(_("Images must be sent as a list of file URLs"))
	validate_image_urls(file_urls)

	# A type Python cannot guess passes: a phone's HEIC photo, or a URL with no extension.
	other_files = [
		url for url in file_urls if not (mimetypes.guess_type(url)[0] or "image/").startswith("image/")
	]
	# //// Neoffice — the content too: upstream reads the name alone, and a text named .png became a cover nothing can draw.
	other_files += [url for url in file_urls if url not in other_files and not is_picture(url)]
	if other_files:
		frappe.throw(_("These files are not images: {0}").format(", ".join(other_files)))
	return file_urls


# //// Neoffice — added (no upstream equivalent): how a HEIC or AVIF file starts, which Pillow opens only with a plugin.
PHONE_PHOTOS = tuple(b"ftyp" + brand for brand in (b"heic", b"heix", b"hevc", b"mif1", b"msf1", b"avif"))


# //// Neoffice — added function (no upstream equivalent)
def is_picture(file_url: str) -> bool:
	"""What Pillow opens, a drawing (SVG), or a phone's HEIC; a file kept elsewhere or missing on the disk is not judged."""
	path = get_disk_path(file_url)
	if not path or not os.path.isfile(path):
		return True
	with open(path, "rb") as file:
		start = file.read(4096)
	return b"<svg" in start.lower() or start[4:12] in PHONE_PHOTOS or can_be_reduced(file_url)


# //// Neoffice — added function (no upstream equivalent)
def can_be_reduced(file_url: str) -> bool:
	"""Whether Pillow opens it, to draw a small copy: a drawing or a phone's HEIC has none. Not judged when it is elsewhere."""
	path = get_disk_path(file_url)
	if not path:
		return True
	try:
		with Image.open(path):
			return True
	except Exception:
		return False


# //// Neoffice — added function (no upstream equivalent)
def get_disk_path(file_url: str) -> str | None:
	if file_url.startswith("/files/"):
		return frappe.get_site_path("public", file_url.split("?")[0].lstrip("/"))


def validate_image_urls(file_urls, names_by_url: dict | None = None):
	"""Every URL must resolve to a public File. A missing and a private one get the same error, so it
	tells nothing about other people's files. Chunked: one IN (...) of every upload falls apart."""
	unique_urls = list(dict.fromkeys(file_urls))
	if not unique_urls:
		return

	public_urls = set()
	for url_chunk in create_batch(unique_urls, IN_CLAUSE_CHUNK_SIZE):
		public_urls.update(
			frappe.get_all("File", filters={"file_url": ["in", url_chunk], "is_private": 0}, pluck="file_url")
		)

	names_by_url = names_by_url or {}
	unavailable = [names_by_url.get(url, url) for url in unique_urls if url not in public_urls]
	if unavailable:
		frappe.throw(
			_("These images are not available. Upload them again: {0}").format(", ".join(unavailable))
		)
