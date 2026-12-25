# //// Neoffice — added file (no upstream equivalent)
"""What a test needs to say something of an item in the shop: its Website Item (webshop_catalog/shop_sheet.py), whose type
stands in on a bench without the webshop."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields, delete_custom_fields

from commera.tests import webshop_stand_ins
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.fields import install_fields

SHEETS = (
	"Website Item Video",
	"Website Item Tabbed Section",
	"Website Offer",
	"Website Item Group",
	"Recommended Items",
	"Item Collection",
	"Website Item",
)
CONDITION_FIELDS = (
	("item_condition", "Select", "New\nRefurbished\nSecond-hand", "description"),
	("condition_grade", "Select", "\nLike New\nVery Good\nGood\nFair", "item_condition"),
	("condition_of_item", "Link", "Item", "condition_grade"),
	("condition_details", "Small Text", None, "condition_of_item"),
)


def use_sheets(case) -> None:
	"""Called in setUpClass, after super(). What is made for the class goes with it."""
	case.addClassCleanup(webshop_stand_ins.drop, webshop_stand_ins.ensure(SHEETS))
	install_fields("shop_sheet")
	frappe.db.commit()


def use_condition_fields(case) -> None:
	"""The fields the webshop put on the Item, as a site that had it keeps them: Commera makes none and reads none."""
	meta = frappe.get_meta("Item")
	missing = [
		{
			"fieldname": name,
			"fieldtype": fieldtype,
			"label": name.replace("_", " ").title(),
			"options": options,
			"insert_after": after,
		}
		for name, fieldtype, options, after in CONDITION_FIELDS
		if not meta.has_field(name)
	]
	if missing:
		create_custom_fields({"Item": missing})
		case.addClassCleanup(drop_condition_fields, missing)
	frappe.db.commit()


def drop_condition_fields(made: list) -> None:
	frappe.db.rollback()
	delete_custom_fields({"Item": made})
	frappe.clear_cache(doctype="Item")
	frappe.db.commit()


def mark(item_code: str, condition: str | None, **state) -> None:
	"""The state of this unit alone, as its Website Item says it."""
	shop_sheet.write_item(item_code, {shop_sheet.CONDITION: condition, **state})


def say(product: str, **said) -> None:
	"""What the merchant writes of a product in the shop: the fields of its Website Item, and the rows of its tables."""
	tables = {field: rows for field, rows in said.items() if field in shop_sheet.TABLES}
	values = {field: value for field, value in said.items() if field not in tables}
	shop_sheet.write_product(product, values, tables)


def read(item_code: str, *fields):
	"""What the Website Item of this item says, a table as its rows."""
	name = shop_sheet.get_sheet(item_code)
	doc = frappe.get_doc(shop_sheet.WEBSITE_ITEM, name) if name else {}
	found = tuple(doc.get(field) for field in fields)
	return found[0] if len(fields) == 1 else found
