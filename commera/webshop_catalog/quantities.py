# //// Neoffice — added file (no upstream equivalent)
"""A quantity as a shopper reads it, in the unit of what is sold: 3 pieces, 2 boxes, 4 m."""

import frappe
from babel import Locale, UnknownLocaleError
from frappe import _
from frappe.utils import cstr, flt

from commera.catalog.base_prices import get_sales_units
from commera.sdk import format as formats

# A piece, under the names it has on a site of the fleet.
PIECES = {"nos", "unit", "each", "piece", "unité", "pièce", "pce", "pcs", "pc", "stk", "stück", "pezzo"}
# A measure is written with its symbol, the same in every language of a shop.
SYMBOLS = {
	"millimeter": "mm",
	"millimètre": "mm",
	"centimeter": "cm",
	"centimètre": "cm",
	"meter": "m",
	"mètre": "m",
	"kilometer": "km",
	"square meter": "m²",
	"mètre carré": "m²",
	"cubic meter": "m³",
	"hectare": "ha",
	"gram": "g",
	"gramme": "g",
	"kilogram": "kg",
	"tonne": "t",
	"millilitre": "ml",
	"centilitre": "cl",
	"decilitre": "dl",
	"décilitre": "dl",
	"litre": "l",
	"hour": "h",
	"heure": "h",
	"minute": "min",
}
SYMBOLS |= {symbol: symbol for symbol in SYMBOLS.values()}


def get_reader_locale() -> Locale:
	"""The language of the page, for the numbers and dates of a sentence."""
	try:
		return Locale.parse((frappe.local.lang or "en").replace("-", "_"))
	except (UnknownLocaleError, ValueError):
		return Locale("en")


def write_quantity(quantity: float) -> str:
	return formats.number(quantity, 0 if quantity == int(quantity) else 2)


def get_unit_names() -> dict[str, tuple[str, str]]:
	"""{unit: its name for one and for several}. With a context: ERPNext's own French for « Set » is a verb."""
	box = _("box", context="Unit of measure"), _("boxes", context="Unit of measure")
	carton = _("carton", context="Unit of measure"), _("cartons", context="Unit of measure")
	bottle = _("bottle", context="Unit of measure"), _("bottles", context="Unit of measure")
	pair = _("pair", context="Unit of measure"), _("pairs", context="Unit of measure")
	day = _("day", context="Unit of measure"), _("days", context="Unit of measure")
	night = _("night", context="Unit of measure"), _("nights", context="Unit of measure")
	week = _("week", context="Unit of measure"), _("weeks", context="Unit of measure")
	return {
		"piece": (_("piece", context="Unit of measure"), _("pieces", context="Unit of measure")),
		"set": (_("set", context="Unit of measure"), _("sets", context="Unit of measure")),
		"pack": (_("pack", context="Unit of measure"), _("packs", context="Unit of measure")),
		"box": box,
		"boîte": box,
		"carton": carton,
		"bottle": bottle,
		"bouteille": bottle,
		"pair": pair,
		"paire": pair,
		"day": day,
		"jour": day,
		"jours": day,
		"night": night,
		"nuit": night,
		"week": week,
		"semaine": week,
	}


def get_key(unit: str | None) -> str:
	return cstr(unit).strip(" .").casefold()


def is_piece(unit: str | None) -> bool:
	"""The usual unit of the site is one too, unless its name says a measure or a box."""
	key = get_key(unit)
	if not key or key in PIECES:
		return True
	if key in SYMBOLS or key in get_unit_names():
		return False
	return unit == frappe.db.get_single_value("Stock Settings", "stock_uom")


def name_unit(unit: str | None, quantity: float = 1) -> str | None:
	"""« box », « boxes », « m ». None for a unit the merchant made: nobody knows its plural."""
	key = "piece" if is_piece(unit) else get_key(unit)
	if symbol := SYMBOLS.get(key):
		return symbol
	if key not in (names := get_unit_names()):
		return None
	number = int(quantity) if quantity == int(quantity) else quantity
	one, several = names[key]
	return one if get_reader_locale().plural_form(number) == "one" else several


def name_counted(unit: str | None, quantity: float) -> str:
	"""What follows the number: « boxes », « m ». The name the merchant typed comes after a multiplication sign."""
	return name_unit(unit, quantity) or f"\N{MULTIPLICATION SIGN} {unit}"


def write_count(quantity: float, unit: str | None) -> str:
	return f"{write_quantity(quantity)} {name_counted(unit, quantity)}"


def write_price_unit(unit: str) -> str:
	"""What one price buys: « per box »."""
	return _("per {0}").format(name_unit(unit) or unit)


def describe_unit(quantity: float | str, unit: str | None) -> dict | None:
	"""What a line says of its unit when it is not sold by the piece."""
	if is_piece(unit):
		return None
	return {"unit": unit, "count": write_count(flt(quantity), unit), "price": write_price_unit(unit)}


def add_units(lines: list[dict]):
	"""The lines of a cart."""
	units = get_measured_units([line["item_code"] for line in lines])
	for line in lines:
		if unit := units.get(line["item_code"]):
			line["sold_by"] = describe_unit(line["qty"], unit)


def get_measured_units(item_codes: list[str], in_stock_units=False) -> dict[str, str]:
	"""The unit of the items that are not counted in pieces: the one they are sold in, or kept in."""
	if not item_codes:
		return {}
	items = frappe.get_all(
		"Item", filters={"name": ("in", item_codes)}, fields=["name", "stock_uom", "sales_uom"]
	)
	units = {
		item.name: item.stock_uom if in_stock_units else item.sales_uom or item.stock_uom for item in items
	}
	pieces = {unit for unit in set(units.values()) if is_piece(unit)}
	return {code: unit for code, unit in units.items() if unit not in pieces}


def get_shown_units(item_codes: list[str]) -> dict[str, str]:
	"""What one price buys, on the page and the cards. Commera only says it of what is kept in another unit than it is sold in: a
	room kept and sold by the night said nothing, and its line in the cart « per night »."""
	return {**get_measured_units(item_codes), **get_sales_units(item_codes)}
