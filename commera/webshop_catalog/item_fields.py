# //// Neoffice — added file (no upstream equivalent)
"""The Item is the ERP's: Commera puts no field on it, all that the shop says of a product is on its Website Item
(shop_sheet.py). Every field Commera makes passes through here, so one upstream declares for the Item never reaches a site."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields as make_custom_fields

ITEM = "Item"


def create_custom_fields(custom_fields: dict, **kwargs) -> None:
	"""Frappe's own, without what `custom_fields` declares for the Item."""
	make_custom_fields(leave_item_alone(custom_fields), **kwargs)


def leave_item_alone(custom_fields: dict) -> dict:
	kept, left_out = {}, set()
	for doctypes, fields in custom_fields.items():
		if isinstance(doctypes, str):
			doctypes = (doctypes,)
		if ITEM in doctypes:
			left_out |= {f"item_code.{field['fieldname']}" for field in fields}
		if others := tuple(doctype for doctype in doctypes if doctype != ITEM):
			kept[others if len(others) > 1 else others[0]] = fields
	return {
		doctypes: [read_nothing(field, left_out) for field in fields] for doctypes, fields in kept.items()
	}


def read_nothing(field: dict, left_out: set[str]) -> dict:
	"""A line that fetches its value from a field the Item has not got refuses every save of its document."""
	return {name: value for name, value in field.items() if name != "fetch_from" or value not in left_out}


# The fields of the Item a merchant writes from Commera, and why each is the ERP's own. The shop writes no other: its texts,
# films, choices and prices on request are on the Website Item. `description` is what the documents print, never the shop's.
WRITTEN = {
	"item_name": "the name every document prints",
	"item_group": "the category, a branch of the ERP's own tree",
	"brand": "the ERP files its purchases and reports by brand",
	"disabled": "archived: neither sold nor bought anywhere",
	"taxes": "the rate its invoices take",
	"gst_hsn_code": "the tax code its invoices print",
	"barcodes": "read at the till and in the warehouse",
	"lead_time_days": "the time the ERP plans with",
	"safety_stock": "the level the stock is watched at",
	"weight_per_unit": "read by the Shipping Rules",
	"weight_uom": "read by the Shipping Rules",
	"length": "read by the Shipping Rules",
	"width": "read by the Shipping Rules",
	"height": "read by the Shipping Rules",
	"dimensions_uom": "read by the Shipping Rules",
}
