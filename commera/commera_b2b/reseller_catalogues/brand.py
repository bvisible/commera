# //// Neoffice — added file (no upstream equivalent). What a reseller may write of their brand.
"""A field not named here is dropped: a form cannot reach the customer or the margins by adding a key. The pages print these
values escaped, nothing here is markup."""

import re

from commera.commera_b2b.reseller_catalogues.refusals import Refused

TEXT_LIMITS = {
	"brand_name": 80,
	"contact_email": 120,
	"contact_phone": 40,
	"contact_website": 120,
	"vat_number": 40,
	"footer_text": 140,
}
ADDRESS = "contact_address"
ADDRESS_LINES, ADDRESS_LENGTH = 4, 300
COLOURS = ("primary_colour", "secondary_colour")
FIELDS = (*TEXT_LIMITS, ADDRESS, *COLOURS)
DEFAULT_COLOURS = {"primary_colour": "#1f2933", "secondary_colour": "#b8a27a"}

COLOUR = re.compile(r"#[0-9a-fA-F]{6}")
EMAIL = re.compile(r"[^@\s<>\"'\\,;]+@[^@\s<>\"'\\,;]+\.[^@\s<>\"'\\,;]+")
HOST = r"(?:[^\W_](?:[\w\-]*[^\W_])?\.)+[^\W_]{2,}"
WEBSITE = re.compile(rf"(?:https?://)?{HOST}(?::\d{{1,5}})?(?:/[^\s\"'<>\\]*)?")
# every control character but the tab, the line feed and the carriage return, which count as spaces
CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def read_text(field: str, value) -> str:
	"""Frappe rewrites a text that holds the sign of a tag: « A & B > C » would be printed « A &amp; B &gt; C »."""
	value = "" if value is None else str(value)
	if CONTROL.search(value) or "<" in value or ">" in value:
		raise Refused("unprintable", field=field)
	return value


def clean_text(field: str, value, limit: int) -> str:
	value = " ".join(read_text(field, value).split())
	if len(value) > limit:
		raise Refused("too_long", field=field)
	return value


def clean_address(value) -> str:
	written = read_text(ADDRESS, value).splitlines()
	lines = [line for line in (" ".join(line.split()) for line in written) if line]
	if len(lines) > ADDRESS_LINES or len("\n".join(lines)) > ADDRESS_LENGTH:
		raise Refused("too_long", field=ADDRESS)
	return "\n".join(lines)


def clean_colour(field: str, value) -> str:
	colour = value or DEFAULT_COLOURS[field]
	if not isinstance(colour, str) or not COLOUR.fullmatch(colour.strip()):
		raise Refused("bad_colour", field=field)
	return colour.strip().lower()


def clean_field(field: str, value) -> str:
	"""One field, checked; empty when it was not sent, or the default colour."""
	if field in COLOURS:
		return clean_colour(field, value)
	if field == ADDRESS:
		return clean_address(value)
	text = clean_text(field, value, TEXT_LIMITS[field])
	if field == "brand_name" and not text:
		raise Refused("required", field=field)
	if field == "contact_email" and text and not EMAIL.fullmatch(text):
		raise Refused("bad_email_field", field=field)
	if field == "contact_website" and text and not WEBSITE.fullmatch(text):
		raise Refused("bad_website", field=field)
	return text


def clean_brand(values) -> dict:
	values = values if isinstance(values, dict) else {}
	return {field: clean_field(field, values.get(field)) for field in FIELDS}


# ---------------------------------------------------------------------------------------------
# Ink that can be read on a colour the reseller chose


def get_luminance(colour: str) -> float:
	def channel(value):
		value /= 255
		return value / 12.92 if value <= 0.03928 else ((value + 0.055) / 1.055) ** 2.4

	red, green, blue = (channel(int(colour[i : i + 2], 16)) for i in (1, 3, 5))
	return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def get_contrast(first: str, second: str) -> float:
	"""The WCAG contrast of two colours: 1 for the same, 21 for black on white."""
	light, dark = sorted((get_luminance(first), get_luminance(second)), reverse=True)
	return (light + 0.05) / (dark + 0.05)


def get_ink_on(colour: str) -> str:
	"""White or near black, whichever reads better on `colour`: a yellow never gets white letters."""
	white, black = "#ffffff", "#171717"
	return white if get_contrast(colour, white) >= get_contrast(colour, black) else black


def get_ink_on_paper(colour: str) -> str:
	"""The brand's colour for a title or a price on white, or near black when it is too pale to be read there."""
	return colour if get_contrast(colour, "#ffffff") >= 4.5 else "#171717"
