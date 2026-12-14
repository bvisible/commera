# //// Neoffice — added file (no upstream equivalent)
"""The custom fields each part of the webshop migration needs, installed only for the keys a site has switched on."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields, delete_custom_fields

from commera.webshop_catalog.keys import KEYS, is_on

FIELDS = {
	"backorder": {
		"Item": [
			{
				"fieldname": "custom_on_backorder",
				"fieldtype": "Check",
				"label": "On Backorder",
				"insert_after": "is_stock_item",
				"description": "Sold on the shop even when out of stock, shown as on backorder.",
			}
		],
		"Commera Settings": [
			{
				"fieldname": "custom_allow_items_not_in_stock",
				"fieldtype": "Check",
				"label": "Allow Items Not In Stock",
				"insert_after": "ecommerce_warehouse",
				"description": "Every item can be ordered out of stock, shown as on backorder.",
			}
		],
	},
}


def get_fields(*names) -> dict[str, list[dict]]:
	"""The named parts' fields, grouped by DocType."""
	fields_by_doctype = {}
	for name in names:
		if name not in KEYS:
			raise KeyError(f"No webshop catalogue part is named {name}")
		for doctype, fields in FIELDS.get(name, {}).items():
			fields_by_doctype.setdefault(doctype, []).extend(fields)
	return fields_by_doctype


def install_fields(*names):
	"""Create or update the named parts' fields; safe to run again."""
	fields_by_doctype = get_fields(*names)
	if fields_by_doctype:
		create_custom_fields(fields_by_doctype, update=True)


def remove_fields(*names):
	fields_by_doctype = get_fields(*names)
	if fields_by_doctype:
		delete_custom_fields(fields_by_doctype)


def install_active_fields():
	"""Called by `after_migrate`: only the parts this site has switched on get their fields."""
	install_fields(*[name for name in FIELDS if is_on(name)])
