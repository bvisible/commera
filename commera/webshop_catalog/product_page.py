# //// Neoffice — added file (no upstream equivalent)
"""What the product page shows of the size a shopper looks at: pictures, references, stock, delivery.

The page asks once, for every size it holds; its script only picks the lines of the chosen one."""

import re
from urllib.parse import parse_qs, urlsplit

import frappe
from babel.numbers import format_decimal
from frappe import _
from frappe.utils import cint, cstr, flt

from commera.booked_items import describe_booking
from commera.discovery.seo import get_gtins
from commera.sdk import format as formats
from commera.shipping.free_delivery import get_product_threshold
from commera.shipping.not_shipped import get_items_not_shipped, say_how_it_comes
from commera.shop_themes.doctype.shop_theme.shop_theme import get_render_theme_context
from commera.shop_themes.sections import get_page_layout, get_section_schema, get_settings
from commera.webshop_catalog import restock
from commera.webshop_catalog.photo_ground import has_white_ground
from commera.webshop_catalog.product_bundle import describe_bundles
from commera.webshop_catalog.promotion import get_size_marks
from commera.webshop_catalog.quantities import (
	get_measured_units,
	get_reader_locale,
	name_counted,
	write_quantity,
)
from commera.webshop_catalog.used_units import (
	add_defect_photos,
	describe_used_units,
	get_grades,
	get_used_offers,
)

# A picture is served as wide as the screen that shows it needs: a phone never loads the large ones, and the
# widest one is asked for in the full screen view alone.
PHONE_WIDTHS = (480, 640, 960)
DESKTOP_WIDTHS = (480, 640, 960, 1280)
FULL_SCREEN_WIDTH = 1920
THUMBNAIL_WIDTH = 160
EXACT, NOTHING = "exact_quantity", "nothing"
# The flags of a product nobody pays on its page (storefront.py): no delivery to promise, no return to announce.
NOTHING_TO_PAY = ("price_on_request", "prices_hidden", "quote_mode", "catalogue_only")
# A quantity is announced from this one down, unless the merchant sets another.
LOW_STOCK = 3
REFERENCE_SETTINGS = {
	"code": "show_reference",
	"barcode": "show_barcode",
	"manufacturer_code": "show_manufacturer_code",
}
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")


def describe_product_page(product, settings=None) -> dict:
	"""Jinja: the lines of the page, by size (`sizes`) and by stock source (`sources`), its media and promises,
	and what a bundle (`bundles`) or a used unit (`used`) says of itself."""
	settings = settings or {}
	bundles, used = describe_bundles(product, settings), describe_used_units(product, settings)
	product = add_defect_photos(product, used)
	variants = product.get("variants") or []
	item_codes = [variant["id"] for variant in variants]
	references = get_references(item_codes, settings)
	booking = describe_booking(product)
	booked = booking["sizes"] if booking else {}
	# What is booked for a day, or handed over without a parcel, is neither delivered nor sent back.
	shipped = not booked and not (item_codes and get_items_not_shipped(item_codes).keys() >= {*item_codes})
	units = get_measured_units(item_codes)
	prices_hidden = bool(product.get("prices_hidden"))
	supply = restock.describe_supply(variants)
	asked = [code for code in get_asked_sizes(product, settings, used) if code not in booked]
	awaited = restock.get_awaited(asked)
	sizes, by_source = {}, {}
	for variant in variants:
		code = variant["id"]
		sizes[code] = {
			"references": references.get(code, {}),
			"stock": get_stock_line(variant, settings, units.get(code), prices_hidden, supply.get(code))
			if code not in booked
			else None,
			"to_order": bool(variant.get("backorder")),
			"notify": code in asked,
			"awaited": code in awaited,
		}
		for source in variant.get("sources") or []:
			held = {
				**variant,
				"quantity_available": source.get("quantity_available"),
				"available": variant.get("available") and source.get("available"),
			}
			if source.get("from_supplier") and held["available"]:
				line = get_order_line(source.get("delivery_days"))
			else:
				line = get_stock_line(held, settings, units.get(code), prices_hidden)
			by_source[f"{code}|{source['warehouse']}"] = line
		if unit := used.get(code):
			sizes[code] |= describe_unit_size(unit, sizes[code]["stock"])
	photos = get_photos(product)
	videos = (product.get("content") or {}).get("videos") or []
	return {
		"sizes": sizes,
		"sources": by_source,
		"photos": photos,
		"videos": [describe_video(video, photos) for video in videos],
		"shipped": shipped,
		"how_it_comes": "" if shipped or booked else say_how_it_comes(item_codes),
		"free_delivery_from": get_free_delivery(product, settings) if shipped else None,
		"booking": booking,
		"rating": get_rating_text(product.get("rating")),
		"bundles": bundles,
		"used": used,
		"grades": get_grades() if used else {},
		"used_offers": get_used_offers(product, settings),
		"promotions": {} if prices_hidden else get_size_marks(item_codes),
		# A size on request among priced ones
		"asks_some": not product.get("price_on_request")
		and any(variant.get("price_on_request") for variant in variants),
	}


def get_asked_sizes(product, settings, used: dict) -> list[str]:
	"""The sold-out sizes the shop offers to write about. One it does not sell, or a used unit gone, never comes back."""
	if not settings.get("show_notify") or not restock.is_offered():
		return []
	if any(product.get(flag) for flag in (*NOTHING_TO_PAY, "sign_in_to_order")):
		return []
	return [
		variant["id"]
		for variant in product.get("variants") or []
		if not variant.get("available") and variant.get("price") is not None and variant["id"] not in used
	]


def describe_unit_size(unit: dict, stock: dict | None) -> dict:
	"""A sold unit says it; the last one is one of a kind: neither its stock nor a quantity makes sense."""
	if unit["sold"]:
		stock = make_line(_("Sold", context="A used unit"), "gray")
	elif unit["unique"]:
		stock = None
	return {"stock": stock, "note": unit["guarantee"], "unique": unit["unique"], "sold": unit["sold"]}


def get_rating_text(rating: dict | None) -> str:
	"""4,8 in French, 4.8 in English: a mark is read as a sentence, not as an amount of the shop."""
	if not rating:
		return ""
	average = flt(rating.get("average"), 1)
	return format_decimal(average, "0.0", locale=get_reader_locale(), numbering_system="latn")


# Pictures and videos


def get_photos(product) -> list[dict]:
	alts = product.get("image_alts") or []
	return [
		{
			"alt": (alts[index] if index < len(alts) else "") or product.get("title") or "",
			"thumbnail": formats.image_url(path, THUMBNAIL_WIDTH),
			"phone": get_srcset(path, PHONE_WIDTHS),
			"desktop": get_srcset(path, DESKTOP_WIDTHS),
			"fallback": formats.image_url(path, PHONE_WIDTHS[-1]),
			"full": formats.image_url(path, FULL_SCREEN_WIDTH),
			"on_white": has_white_ground(path),
		}
		for index, path in enumerate(product.get("images") or [])
	]


def get_srcset(path: str, widths) -> str | None:
	"""None for a picture the shop does not resize (another site's, a drawing): it is served as it is."""
	if not formats.is_resizable(path):
		return None
	return ", ".join(f"{formats.image_url(path, width)} {width}w" for width in widths)


def describe_video(video: dict, photos: list[dict]) -> dict:
	"""Its player and its still, reduced like a photo; without one, the first photo stands for it."""
	still = video.get("poster")
	first = photos[0] if photos else {}
	return {
		**video,
		"embed": None if video.get("is_file") else get_embed_address(video.get("url")),
		"thumbnail": formats.image_url(still, THUMBNAIL_WIDTH) if still else first.get("thumbnail"),
		"poster": formats.image_url(still, PHONE_WIDTHS[-1]) if still else first.get("fallback"),
	}


def get_embed_address(address: str | None) -> str | None:
	"""Where the player of a YouTube or Vimeo video lives; None for any other page, which opens on its own."""
	parts = urlsplit(cstr(address))
	host = (parts.hostname or "").removeprefix("www.").removeprefix("m.")
	path = [piece for piece in parts.path.split("/") if piece]
	video_id = ""
	if host == "youtu.be":
		video_id = path[0] if path else ""
	elif host in ("youtube.com", "youtube-nocookie.com"):
		video_id = (parse_qs(parts.query).get("v") or [""])[0]
		if path and path[0] in ("embed", "shorts", "live"):
			video_id = path[1] if len(path) > 1 else ""
	elif host in ("vimeo.com", "player.vimeo.com"):
		video_id = next((piece for piece in path if piece.isdigit()), "")
		return f"https://player.vimeo.com/video/{video_id}?dnt=1&autoplay=1" if video_id else None
	if not VIDEO_ID.match(video_id):
		return None
	# The address that sets no cookie before the film is started.
	return f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1&rel=0"


# References


def get_references(item_codes: list[str], settings) -> dict[str, dict[str, str]]:
	"""The code, the barcode and the manufacturer's reference of each size, those the merchant shows."""
	shown = [name for name, setting in REFERENCE_SETTINGS.items() if settings.get(setting)]
	if not shown or not item_codes:
		return {}
	read = {
		"code": lambda: {code: code for code in item_codes},
		"barcode": lambda: get_barcodes(item_codes),
		"manufacturer_code": lambda: get_manufacturer_codes(item_codes),
	}
	found = {name: read[name]() for name in shown}
	return {
		code: {name: values[code] for name, values in found.items() if values.get(code)}
		for code in item_codes
	}


def get_barcodes(item_codes: list[str]) -> dict[str, str]:
	"""The barcode a scanner of any shop reads (GTIN, EAN), else the first one the merchant typed."""
	first = {}
	for row in frappe.get_all(
		"Item Barcode",
		filters={"parenttype": "Item", "parent": ("in", item_codes)},
		fields=["parent", "barcode"],
		order_by="idx asc",
	):
		if barcode := cstr(row.barcode).strip():
			first.setdefault(row.parent, barcode)
	return {**first, **get_gtins(item_codes)}


def get_manufacturer_codes(item_codes: list[str]) -> dict[str, str]:
	"""The part number written on the item, else the first one of its list of manufacturers."""
	codes = {
		row.name: cstr(row.default_manufacturer_part_no).strip()
		for row in frappe.get_all(
			"Item", filters={"name": ("in", item_codes)}, fields=["name", "default_manufacturer_part_no"]
		)
	}
	missing = [item_code for item_code in item_codes if not codes.get(item_code)]
	if missing:
		for row in frappe.get_all(
			"Item Manufacturer",
			filters={"item_code": ("in", missing), "manufacturer_part_no": ("is", "set")},
			fields=["item_code", "manufacturer_part_no"],
			order_by="is_default desc, creation asc",
		):
			if not codes.get(row.item_code):
				codes[row.item_code] = cstr(row.manufacturer_part_no).strip()
	return {code: value for code, value in codes.items() if value}


# Stock


def get_stock_line(
	variant: dict, settings, unit: str | None = None, prices_hidden=False, supply: dict | None = None
) -> dict | None:
	"""{text, short, tone} for one size, or None when there is nothing to say about its stock."""
	if variant.get("price_on_request") or (variant.get("price") is None and not prices_hidden):
		return None
	supply = supply or {}
	shown = settings.get("stock_display")
	if not variant.get("available"):
		if (expected := supply.get("expected")) and shown != NOTHING:
			text = _("Sold out, expected back on {0}").format(restock.write_day(expected))
			return make_line(text, "gray", _("Sold out"))
		return make_line(_("Sold out"), "gray")
	if variant.get("backorder"):
		return get_order_line(supply.get("days"))
	quantity = variant.get("quantity_available")
	# Nothing counts a service, a download or a shop that sells without stock: no stock is claimed.
	if quantity is None or shown == NOTHING:
		return None
	left = flt(quantity, 2) if unit else int(flt(quantity))
	if left <= 0:  # part of a piece, or a stock another order has just taken: no "0 pieces left"
		return None
	if left <= get_low_stock(settings):
		return make_line(get_last_pieces(left, unit), "amber", counted=True)
	if shown != EXACT:
		return make_line(_("In stock"), "green")
	short = _("In stock: {0}").format(write_quantity(left))
	return make_line(get_exact_stock(left, unit), "green", short, counted=True)


def get_order_line(days: int | None) -> dict:
	"""A size the shop orders from its supplier once it is bought."""
	if not days:
		return make_line(_("On backorder: it ships when it is back in stock."), "amber", _("On backorder"))
	text = (
		_("On order, ships within 1 day") if days == 1 else _("On order, ships within {0} days").format(days)
	)
	return make_line(text, "amber", _("On backorder"))


def get_low_stock(settings) -> int:
	limit = settings.get("low_stock")
	return LOW_STOCK if limit is None or limit == "" else cint(limit)


def get_last_pieces(left: float, unit: str | None) -> str:
	if unit:
		return _("Only {0} {1} left").format(write_quantity(left), name_counted(unit, left))
	return _("Only 1 piece left") if left == 1 else _("Only {0} pieces left").format(formats.number(left))


def get_exact_stock(left: float, unit: str | None) -> str:
	if unit:
		return _("In stock: {0} {1}").format(write_quantity(left), name_counted(unit, left))
	return _("In stock: 1 piece") if left == 1 else _("In stock: {0} pieces").format(formats.number(left))


def make_line(text: str, tone: str, short: str | None = None, counted=False) -> dict:
	"""`short` is what the buy bar of a phone has room for; `counted` when the line gives the quantity left."""
	line = {"text": text, "tone": tone, "short": short or text}
	return {**line, "counted": True} if counted else line


# Promises


def get_free_delivery(product, settings) -> float | None:
	"""The sum from which this buyer's delivery is free; nothing where nothing is sold on this page."""
	if not settings.get("show_free_delivery") or any(product.get(flag) for flag in NOTHING_TO_PAY):
		return None
	if not product.get("variants"):
		return None
	return get_product_threshold(product["currency"])


def get_main_settings() -> dict:
	"""What the merchant chose for the product page, for whoever speaks of a product elsewhere (a card, the cart)."""
	theme = get_render_theme_context()
	sections = get_page_layout(theme, "product")["sections"]
	saved = next((row.get("settings") for row in sections if row["type"] == "main_product"), None)
	schema = get_section_schema(theme["dirs"], "main_product") or {}
	return get_settings(schema.get("settings"), saved, theme)


def shows_free_delivery() -> bool:
	"""The merchant's switch of the product page answers for the cart too."""
	return get_main_settings().get("show_free_delivery") is not False
