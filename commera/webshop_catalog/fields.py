# //// Neoffice — added file (no upstream equivalent)
"""The custom fields each part of the webshop migration needs, installed only for the keys a site has switched on."""

from frappe.custom.doctype.custom_field.custom_field import create_custom_fields, delete_custom_fields

from commera.webshop_catalog.keys import KEYS, is_on

CONTENT_SECTION = {
	"fieldname": "custom_webshop_content_section",
	"fieldtype": "Section Break",
	"label": "Product Page Content",
	"insert_after": "description",
	"collapsible": 1,
}
BLOCKS_FIELDS = [
	CONTENT_SECTION,
	{
		"fieldname": "custom_product_blocks",
		"fieldtype": "Table",
		"label": "Videos, Tabs And Offers",
		"options": "Commera Product Block",
		"insert_after": "custom_webshop_content_section",
	},
]

FIELDS = {
	"migration": {
		"Commera Settings": [
			{
				"fieldname": "custom_webshop_migration_journal",
				"fieldtype": "Long Text",
				"label": "Webshop Migration Journal",
				"insert_after": "ecommerce_warehouse",
				"hidden": 1,
				"read_only": 1,
			}
		]
	},
	"price_on_request": {
		"Item": [
			{
				"fieldname": "custom_price_on_request",
				"fieldtype": "Check",
				"label": "Price On Request",
				"insert_after": "is_stock_item",
				"description": 'Published with no price: the shop shows "Price on request" and a way to ask.',
			}
		]
	},
	"descriptions": {
		"Item": [
			CONTENT_SECTION,
			{
				"fieldname": "custom_short_description",
				"fieldtype": "Small Text",
				"label": "Short Description",
				"insert_after": "custom_webshop_content_section",
				"description": "One line under the product title.",
			},
			{
				"fieldname": "custom_long_description",
				"fieldtype": "Text Editor",
				"label": "Long Description",
				"insert_after": "custom_short_description",
				"description": "Replaces the description on the product page; ERP documents keep the description.",
			},
		]
	},
	"videos": {"Item": BLOCKS_FIELDS},
	"tabs": {"Item": BLOCKS_FIELDS},
	"offers": {"Item": BLOCKS_FIELDS},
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
			known = fields_by_doctype.setdefault(doctype, [])
			known.extend(field for field in fields if field not in known)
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
