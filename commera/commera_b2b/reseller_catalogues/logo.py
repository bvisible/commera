# //// Neoffice — added file (no upstream equivalent). A reseller's logo, rebuilt from its pixels.
"""The one thing of a catalogue that is a file: it is rebuilt as a PNG from its pixels, and nothing else it carried stays. An SVG
is refused, it can hold a script. Its size and its pixels are bounded before it is decoded."""

import base64
import binascii
import io

from PIL import Image, ImageFile, ImageOps

from commera.commera_b2b.reseller_catalogues.refusals import Refused

MAX_BYTES = 2 * 1024 * 1024
MAX_PIXELS = 25_000_000
MAX_SIDE = 600
ALLOWED_FORMATS = ("PNG", "JPEG")


def clean_logo(raw: bytes) -> bytes:
	"""`raw` as the PNG that will be kept, or a Refused."""
	# Frappe reads half-sent pictures for the whole process (LOAD_TRUNCATED_IMAGES, core/doctype/file): here it would keep a
	# half-sent logo with a grey bottom, so it is turned off for this one file, then given back as it was.
	forgiving = ImageFile.LOAD_TRUNCATED_IMAGES
	ImageFile.LOAD_TRUNCATED_IMAGES = False
	try:
		return _clean(raw)
	finally:
		ImageFile.LOAD_TRUNCATED_IMAGES = forgiving


def _clean(raw):
	if not raw:
		raise Refused("logo_not_an_image")
	if len(raw) > MAX_BYTES:
		raise Refused("logo_too_large")
	try:
		with Image.open(io.BytesIO(raw)) as header:
			image_format, size = header.format, header.size
		if image_format not in ALLOWED_FORMATS:
			raise Refused("logo_format")
		if size[0] * size[1] > MAX_PIXELS:
			raise Refused("logo_too_many_pixels")
		with Image.open(io.BytesIO(raw)) as image:
			image.load()
			# a photo taken sideways is stored sideways and says so in its EXIF: turn it first
			image = ImageOps.exif_transpose(image)
			transparent = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
			image = image.convert("RGBA" if transparent else "RGB")
			image.thumbnail((MAX_SIDE, MAX_SIDE))
			# a fresh image carries the pixels and nothing else
			clean = Image.new(image.mode, image.size)
			clean.paste(image)
		out = io.BytesIO()
		clean.save(out, "PNG", optimize=True)
		return out.getvalue()
	except Refused:
		raise
	except Exception:
		# a truncated file, bytes that only look like an image, a decoder that gave up
		raise Refused("logo_not_an_image") from None


def read_upload(text) -> str:
	"""The base64 of the clean PNG, from the `data:image/…;base64,…` a browser sends."""
	if not isinstance(text, str) or len(text) > MAX_BYTES * 4 // 3 + 100:
		raise Refused("logo_too_large" if isinstance(text, str) else "logo_not_an_image")
	try:
		raw = base64.b64decode(text.split(",", 1)[-1], validate=True)
	except (binascii.Error, ValueError):
		raise Refused("logo_not_an_image") from None
	return base64.b64encode(clean_logo(raw)).decode()
