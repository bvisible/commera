# //// Neoffice — added file (no upstream equivalent). What a shop's gift card looks like: its logo, its colour, its model.
"""The logo and the colour are the shop's own, read where its site keeps them; the merchant chooses the model, and a
colour only where he does not follow the shop."""

import base64
import io
import re

import frappe
from frappe import _
from frappe.utils.caching import request_cache
from frappe.utils.data import flt

from commera import shop
from commera.commera_loyalty import card_art
from commera.sdk.format import money
from commera.storefront.access import get_store_name

SETTINGS = "Commera Gift Card Settings"
SITE_CHROME = "Website Header Footer Variant"
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")
PICTURE_CACHE = "commera:gift_card_drawing"
KEPT_FOR, RETRIED_AFTER = 24 * 60 * 60, 5 * 60  # a picture read, one that could not be
# A logo is drawn 340 units wide at most: twice that is sharp, and light enough to travel inside each card.
LOGO_WIDTH = 720
SMALL_LOGO_WIDTH = 220  # a thumbnail: the account shows as many cards as the buyer has
SMALL_PHOTO_WIDTH = 220
MARKS_AT_MOST = 6
BLOCK_EDGE = 0.8  # how much of a logo's edge is filled where it stands on a block of its own


@request_cache
def get_look(stamp: str | None = None, model: str | None = None) -> dict:
	"""The look of the cards of the shop of `stamp`, else of this request's. `model` previews another drawing."""
	settings = frappe.get_cached_doc(SETTINGS)
	site = get_site_look(stamp)
	model = model or settings.card_model
	photo = read_photo(settings.card_photo) if model == card_art.PHOTO else None
	drawable = model in card_art.MODELS and (photo or model != card_art.PHOTO)
	look = {
		"name": site["name"],
		"model": model if drawable else card_art.RIBBON,
		"photo": photo,
		"colour": as_hex(settings.card_colour) or as_hex(site["colour"]) or card_art.INK,
	}
	return look | (read_logo(site["logo"]) or {})


def get_site_look(stamp: str | None) -> dict:
	"""The name, the logo and the colour of a shop: its site's header first, then the shop's theme."""
	from commera.shop_themes.jinja_helpers import get_shop_theme_settings
	from commera.storefront.branding import get_configured_brand_assets

	name = shop.get_shop_of(stamp) if stamp else shop.get_shop()
	chrome = {}
	if frappe.db.exists("DocType", SITE_CHROME, cache=True):
		fields = ["logo_type", "logo_image", "primary_color"]
		site = name or shop.get_default_name()
		chrome = (site and frappe.db.get_value(SITE_CHROME, site, fields, as_dict=True)) or {}
	theme = get_shop_theme_settings()
	title = name and frappe.db.get_value("Website Profile", name, "title", cache=True)
	return {
		"name": title or get_store_name(),
		"logo": (chrome.get("logo_type") == "Image" and chrome.get("logo_image"))
		or theme.get("logo")
		or get_configured_brand_assets()["logo"],
		# The theme is common to the shops of a site: a second shop's own colour comes before it.
		"colour": (name and chrome.get("primary_color"))
		or theme.get("brand_color")
		or chrome.get("primary_color"),
	}


def as_hex(colour: str | None) -> str | None:
	colour = (colour or "").strip()
	if len(colour) == 4 and colour.startswith("#"):
		colour = "#" + "".join(2 * part for part in colour[1:])
	return colour if HEX.match(colour) else None


# The logo: its size, its colours, and whether it brings its own ground


def read_logo(url: str | None) -> dict | None:
	"""{logo, marks} for the drawing; None for a shop without a logo we can read: its name is written instead."""
	return read_picture("logo", url, measure_logo)


def read_photo(url: str | None) -> dict | None:
	"""None for a photo we cannot read: the card takes the ribbon instead."""
	return read_picture("photo", url, embed_photo)


def read_picture(kind: str, url: str | None, read):
	"""A file nobody can read closes neither the page that sells the card nor the e-mail that brings one."""
	if not url:
		return None
	key = f"{PICTURE_CACHE}:{kind}:{url}"
	kept = frappe.cache.get_value(key, expires=True)
	if kept is None:
		try:
			kept = read(url) or {}
		except Exception:
			kept = {}
			title = f"Gift card: the {kind} cannot be read"
			frappe.log_error(title=title, message=f"{url}\n{frappe.get_traceback()}")
		frappe.cache.set_value(key, kept, expires_in_sec=KEPT_FOR if kept else RETRIED_AFTER)
	return kept or None


def forget_pictures():
	frappe.cache.delete_keys(PICTURE_CACHE)


def read_file(url: str, folders: tuple = ("/files/", "/assets/")) -> bytes | None:
	"""The content of a file of this site. Nothing is fetched from elsewhere, nor by a way out of its folder."""
	if not url.startswith(folders) or ".." in url.split("/"):
		return None
	if not url.startswith("/assets/"):
		name = frappe.db.get_value("File", {"file_url": url})
		content = name and frappe.get_doc("File", name).get_content()
		return content.encode() if isinstance(content, str) else content
	with open(frappe.get_site_path("..", url.lstrip("/")), "rb") as asset:
		return asset.read()


def measure_logo(url: str) -> dict | None:
	from PIL import Image

	from commera.commera_loyalty.card_image import rasterize

	content = read_file(url)
	if not content:
		return None
	drawn = url.lower().split("?")[0].endswith(".svg")
	image = Image.open(io.BytesIO(rasterize(content) if drawn else content)).convert("RGBA")
	image = image.crop(image.getchannel("A").getbbox())
	image.thumbnail((LOGO_WIDTH, LOGO_WIDTH))
	ground = get_own_ground(image)
	logo = {"href": as_data_url(image), "width": image.width, "height": image.height, "plate": ground}
	marks = [] if ground else get_marks(image)
	if image.width > SMALL_LOGO_WIDTH:
		image.thumbnail((SMALL_LOGO_WIDTH, SMALL_LOGO_WIDTH))
		logo["small_href"] = as_data_url(image)
	return {"logo": logo, "marks": marks}


def get_own_ground(image) -> str | None:
	"""The colour of the block a logo is drawn on, read all along its edge: letters cut to size fill its corners too,
	but leave gaps between them. The corners of a block can be round."""
	right, bottom = image.width - 1, image.height - 1
	edge = [image.getpixel((x, y)) for x in range(image.width) for y in (0, bottom)]
	edge += [image.getpixel((x, y)) for y in range(image.height) for x in (0, right)]
	filled = [pixel for pixel in edge if pixel[3] > 250]
	if len(filled) < len(edge) * BLOCK_EDGE:
		return None
	return "#" + "".join(
		f"{sorted(pixel[index] for pixel in filled)[len(filled) // 2]:02x}" for index in range(3)
	)


def get_marks(image) -> list[str]:
	"""The colours a logo is really made of: each one that covers a tenth of it or more."""
	small = image.copy()
	small.thumbnail((160, 160))
	seen = [pixel[:3] for pixel in small.getdata() if pixel[3] > 200]
	if not seen:
		return []
	groups = {}
	for pixel in seen:
		groups.setdefault(tuple(part // 48 for part in pixel), []).append(pixel)
	large = sorted(
		(group for group in groups.values() if len(group) >= len(seen) / 10), key=len, reverse=True
	)
	return [
		"#" + "".join(f"{sum(pixel[index] for pixel in group) // len(group):02x}" for index in range(3))
		for group in (large or [seen])[:MARKS_AT_MOST]
	]


def as_data_url(image) -> str:
	out = io.BytesIO()
	image.save(out, "PNG", optimize=True)
	return f"data:image/png;base64,{base64.b64encode(out.getvalue()).decode()}"


def embed_photo(url: str) -> dict | None:
	"""A photo inside the drawing: an SVG shown as a picture loads nothing from outside. The merchant chose it to be
	seen, and Frappe files what a form uploads as private: it is read there too."""
	from PIL import Image, ImageOps

	content = read_file(url, ("/files/", "/private/files/", "/assets/"))
	if not content:
		return None
	image = ImageOps.exif_transpose(Image.open(io.BytesIO(content))).convert("RGB")
	image = ImageOps.fit(image, (card_art.HEIGHT * 3 // 2, card_art.HEIGHT * 2))
	photo = {"href": as_jpeg_url(image)}
	image.thumbnail((SMALL_PHOTO_WIDTH, card_art.HEIGHT))
	return {**photo, "small_href": as_jpeg_url(image)}


def as_jpeg_url(image) -> str:
	out = io.BytesIO()
	image.save(out, "JPEG", quality=82, optimize=True)
	return f"data:image/jpeg;base64,{base64.b64encode(out.getvalue()).decode()}"


# The card, for a template


def say_amount(amount: float, currency: str | None = None) -> str:
	"""Written as the shop writes its prices, in the company's currency unless another is named."""
	from commera.commera_loyalty.points import say_money

	if not amount:
		return ""
	return money(flt(amount), currency) if currency else say_money(amount)


def draw_gift_card(
	amount: float = 0, *, currency: str | None = None, stamp: str | None = None, **options
) -> str:
	"""The SVG of a card worth `amount` in the shop of `stamp`, else of this request's."""
	uid = f"gift{frappe.generate_hash(length=8)}"
	worth = say_amount(amount, currency)
	return card_art.draw_card(get_look(stamp), flt(amount), worth, _("Gift card"), uid=uid, **options)


def draw_gift_card_frames(amounts: list[float], currency: str | None = None) -> list[dict]:
	"""What a live card shows at each of `amounts`, for the page to go from one to the next."""
	look, name = get_look(), _("Gift card")
	return [card_art.draw_frame(look, flt(amount), say_amount(amount, currency), name) for amount in amounts]
