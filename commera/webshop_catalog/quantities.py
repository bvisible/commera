# //// Neoffice — added file (no upstream equivalent)
"""A quantity as a shopper reads it: in pieces, or in the unit of what is measured (4 m, 2 kg)."""

import frappe
from babel import Locale, UnknownLocaleError

from commera.sdk import format as formats

# A piece, under the names it has on a site of the fleet: few of them are ticked "Must be Whole Number".
PIECES = {"Nos", "Unit", "Piece", "Unité", "Pièce", "Stk", "Stück", "Pezzo"}


def get_reader_locale() -> Locale:
	"""The language of the page, for the numbers and dates of a sentence."""
	try:
		return Locale.parse((frappe.local.lang or "en").replace("-", "_"))
	except (UnknownLocaleError, ValueError):
		return Locale("en")


def write_quantity(quantity: float) -> str:
	return formats.number(quantity, 0 if quantity == int(quantity) else 2)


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
	whole = frappe.get_all(
		"UOM", filters={"name": ("in", list(set(units.values()))), "must_be_whole_number": 1}, pluck="name"
	)
	usual = frappe.db.get_single_value("Stock Settings", "stock_uom")
	counted = PIECES.union(whole, [usual])
	return {code: unit for code, unit in units.items() if unit and unit not in counted}
