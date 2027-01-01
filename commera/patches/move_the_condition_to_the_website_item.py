# //// Neoffice — added file (no upstream equivalent)
"""The state of a used unit is read on its Website Item. Until now the Item said it, in the fields the webshop had put
there: what each says is written on the sheet of the unit, for those the shop knows. The Item itself is left as it is."""

import frappe
from frappe.utils import create_batch, cstr

from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.webshop_catalog import condition, shop_sheet

PAGE = "Style Attribute Variant"


def execute():
	fields = [field for field in shop_sheet.CONDITION_FIELDS if frappe.db.has_column("Item", field)]
	if condition.FIELD not in fields or not shop_sheet.has_field(condition.FIELD):
		return
	used = frappe.get_all(
		"Item", filters={condition.FIELD: ("in", list(condition.FEED_VALUES))}, pluck="name"
	)
	# A sheet that said « used » of an item the ERP says new was not believed: it says « new » from now on.
	items = read_families({*used, *condition.select_used().run(pluck=True)}, fields)
	known = get_known(items)
	# The products first: a size without a sheet of its own says what its product's says.
	for code, item in sorted(items.items(), key=lambda found: (bool(found[1].variant_of), found[0])):
		if code in known and shop_sheet.write_item(code, {field: item[field] or None for field in fields}):
			print(f"{code}: {cstr(item[condition.FIELD]) or shop_sheet.NEW}, taken from the Item")


def read_families(codes: set, fields: list) -> dict[str, frappe._dict]:
	"""These items, and every size of those that have some."""
	items = {}
	for chunk in create_batch(sorted(codes), IN_CLAUSE_CHUNK_SIZE):
		for column in ("name", "variant_of"):
			for row in frappe.get_all(
				"Item", filters={column: ("in", chunk)}, fields=["name", "variant_of", *fields]
			):
				items[row.name] = row
	return items


def get_known(items: dict) -> set[str]:
	"""Those the shop has a sheet or a page for: an item that was never in the shop gets no sheet here."""
	sheets = shop_sheet.read_rows({*items, *(item.variant_of for item in items.values())})
	known = {code for code, item in items.items() if code in sheets or item.variant_of in sheets}
	for chunk in create_batch([code for code in items if code not in known], IN_CLAUSE_CHUNK_SIZE):
		sold = {"parenttype": PAGE, "item_code": ("in", chunk)}
		known.update(frappe.get_all("Color Size Item", filters=sold, pluck="item_code"))
		known.update(frappe.get_all(PAGE, filters={"item_style": ("in", chunk)}, pluck="item_style"))
	return known
