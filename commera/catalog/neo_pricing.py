# //// Neoffice — added file (no upstream equivalent)
"""A price per sales unit, and the rate written on a price list."""

import frappe
from erpnext.stock.get_item_details import get_conversion_factor
from frappe.utils import create_batch
from frappe.utils.data import cstr, flt

from commera.base_prices import get_sales_units
from commera.utils import IN_CLAUSE_CHUNK_SIZE
from commera.webshop_catalog.stock import get_sales_unit_factors


# For the rates above. The unit of the row decides, as public_rates_query reads it: a price of
# one sales unit is written in that unit, or in a list whose prices follow no unit.
def get_stock_units_priced(rows: list, price_list: str) -> dict[str, float]:
	"""{item: the stock units its price buys}, for the items priced by a sales unit that is not their stock unit."""
	sales_units = {}
	for chunk in create_batch([row.item_code for row in rows], IN_CLAUSE_CHUNK_SIZE):
		sales_units.update({cstr(code): unit for code, unit in get_sales_units(chunk).items()})
	if sales_units and not frappe.db.get_value("Price List", price_list, "price_not_uom_dependent"):
		# Sizes priced on their template share its row.
		price_of = {cstr(row.item_code): row.price_name for row in rows if cstr(row.item_code) in sales_units}
		written_in = {}
		for chunk in create_batch(list(set(price_of.values())), IN_CLAUSE_CHUNK_SIZE):
			found = frappe.get_all("Item Price", filters={"name": ["in", chunk]}, fields=["name", "uom"])
			written_in.update({row.name: row.uom for row in found})
		sales_units = {
			code: unit for code, unit in sales_units.items() if written_in.get(price_of[code]) == unit
		}
	if not sales_units:
		return {}

	units = {cstr(code): factor for code, factor in get_sales_unit_factors(list(sales_units)).items()}
	# Without a row on the item, its template's, else the whole site's.
	for code in sales_units.keys() - units.keys():
		units[code] = flt(get_conversion_factor(code, sales_units[code])["conversion_factor"]) or 1
	return units


def save_price_rate(price_name: str, rate: float) -> None:
	"""See set_item_price_rate."""
	item_price = frappe.get_doc("Item Price", price_name)
	item_price.price_list_rate = rate
	item_price.save()
