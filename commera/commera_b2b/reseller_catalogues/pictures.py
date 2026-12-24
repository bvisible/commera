# //// Neoffice — added file (no upstream equivalent). The pictures of a page to print, made small and put inside it.
"""Each picture is made again at the size it is printed at and travels inside the page: the engine is never asked to fetch
anything. Only the public files of the site and of its apps are read, whatever address a product names."""

import base64
import io
import os
from urllib.parse import unquote, urlsplit

import frappe
from PIL import Image, ImageFile, ImageOps, ImageStat

MAX_BYTES = 15 * 1024 * 1024
MAX_PIXELS = 60_000_000
FILES, ASSETS = "/files/", "/assets/"


def get_path(address: str | None) -> str | None:
	"""The file of the site behind the address of a picture, or None: another host, a private file, a folder above."""
	if not address:
		return None
	path = unquote(urlsplit(address).path)
	if "\x00" in path:
		return None
	if path.startswith(FILES):
		folder, name = frappe.get_site_path("public", "files"), path[len(FILES) :]
	elif path.startswith(ASSETS):
		app, _slash, name = path[len(ASSETS) :].partition("/")
		if app not in frappe.get_installed_apps():
			return None
		folder = frappe.get_app_path(app, "public")
	else:
		return None
	root = os.path.realpath(folder)
	found = os.path.realpath(os.path.join(root, name))
	return found if found.startswith(root + os.sep) and os.path.isfile(found) else None


def shrink(raw: bytes, side: int, quality: int) -> bytes | None:
	"""A JPEG no longer than `side`, on white, upright; None when it cannot be read whole."""
	forgiving = ImageFile.LOAD_TRUNCATED_IMAGES
	ImageFile.LOAD_TRUNCATED_IMAGES = False
	try:
		with Image.open(io.BytesIO(raw)) as image:
			if image.size[0] * image.size[1] > MAX_PIXELS:
				return None
			if image.format == "JPEG":
				image.draft(None, (side, side))  # decoded at a fraction of its size
			image.load()
			image = ImageOps.exif_transpose(image)
			if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
				image = image.convert("RGBA")
				image.thumbnail((side, side))
				flat = Image.new("RGB", image.size, (255, 255, 255))
				flat.paste(image, mask=image.getchannel("A"))
				image = flat
			else:
				image = image.convert("RGB")
				image.thumbnail((side, side))
			out = io.BytesIO()
			image.save(out, "JPEG", quality=quality, optimize=True)
			return out.getvalue()
	except Exception:  # a merchant's file that is no picture leaves its place empty
		return None
	finally:
		ImageFile.LOAD_TRUNCATED_IMAGES = forgiving


def embed(address: str | None, side: int, quality: int = 80) -> str:
	"""The picture as a data address, or "" when there is none to print."""
	path = get_path(address)
	if not path or os.path.getsize(path) > MAX_BYTES:
		return ""
	with open(path, "rb") as handle:
		made = shrink(handle.read(), side, quality)
	return to_data(made) if made else ""


def embed_png(address: str | None, side: int) -> str:
	"""A picture that keeps its transparency, such as a logo."""
	path = get_path(address)
	if not path or os.path.getsize(path) > MAX_BYTES:
		return ""
	try:
		with Image.open(path) as image:
			if image.size[0] * image.size[1] > MAX_PIXELS:
				return ""
			image = image.convert("RGBA")
			image.thumbnail((side, side))
			out = io.BytesIO()
			image.save(out, "PNG", optimize=True)
	except Exception:  # as in shrink
		return ""
	return to_data(out.getvalue(), "image/png")


def to_data(content: bytes, kind: str = "image/jpeg") -> str:
	return f"data:{kind};base64,{base64.b64encode(content).decode()}"


def get_ink(logo: str) -> str | None:
	"""The mean colour of what a logo draws, or None when it has a background of its own: that one is laid on white."""
	with Image.open(io.BytesIO(base64.b64decode(logo))) as image:
		if "A" not in image.getbands():
			return None
		image = image.convert("RGBA")
		image.thumbnail((120, 120))
		alpha = image.getchannel("A")
		if alpha.getextrema()[0] > 200:
			return None
		drawn = alpha.point(lambda value: 255 if value > 128 else 0)
		if not drawn.getbbox():
			return None
		red, green, blue = (round(value) for value in ImageStat.Stat(image.convert("RGB"), drawn).mean)
	return f"#{red:02x}{green:02x}{blue:02x}"
