# //// Neoffice — added file (no upstream equivalent)
"""What a variant writes on its Item: the attribute that is its size, its price of the ERP."""

import frappe
from frappe.utils import create_batch
from frappe.utils.data import flt

from commera.catalog import options as upstream
from commera.catalog.option_rules import SIZE_ATTRIBUTE
from commera.option_kinds import SIZE, get_designations, resolve_kind
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE


def add_variant_erp_prices(item_template: str, price, buying_price) -> None:
	"""The rates the ERP's item window puts on its own price lists, one per variant (a
	template carries no price). A list already priced by apply_variant_prices is left as it is."""
	item_codes = frappe.get_all("Item", filters={"variant_of": item_template}, pluck="name")
	stock_uom = frappe.db.get_value("Item", item_template, "stock_uom")
	for settings, fieldname, side, rate in (
		("Selling Settings", "selling_price_list", "selling", price),
		("Buying Settings", "buying_price_list", "buying", buying_price),
	):
		price_list = frappe.db.get_single_value(settings, fieldname)
		if not price_list or flt(rate) <= 0 or not item_codes:
			continue
		priced = set()
		for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
			priced.update(
				frappe.get_all(
					"Item Price",
					filters={"price_list": price_list, "item_code": ["in", chunk]},
					pluck="item_code",
				)
			)
		for item_code in item_codes:
			if item_code in priced:
				continue
			frappe.get_doc(
				{
					"doctype": "Item Price",
					"item_code": item_code,
					"price_list": price_list,
					"price_list_rate": flt(rate),
					side: 1,
					"uom": stock_uom,
				}
			).insert()


def get_taken_off(enabled: set, wanted: set, listed: set, mode: str) -> list:
	"""The variants an edit of the options takes off sale. One the shop did not list, its Website Item deleted, is sold
	elsewhere: upstream disabled its item too. A product being created has no page to list any."""
	return [code for code in enabled if code not in wanted and (mode == "create" or code in listed)]


def set_items_value(item_codes: list, fieldname: str, value) -> None:
	"""Each item is saved as in the ERP (its history, its hooks, its Website Item)."""
	for item_code in item_codes:
		upstream.set_item_value(item_code, fieldname, value)


def get_size_attribute(attributes: list) -> str:
	"""The size a product carries, else the hidden Size of its pages."""
	designations = get_designations()
	sizes = [name for name in attributes if resolve_kind(name, designations) == SIZE]
	return sizes[0] if sizes else SIZE_ATTRIBUTE


def get_stored_attributes(attributes: list, wanted: dict) -> list:
	"""The attributes ERPNext keeps on the item. A hidden axis whose only wanted value is
	its default makes no difference between variants, so the item does not carry it."""
	return [
		attribute
		for index, attribute in enumerate(attributes)
		if attribute not in upstream.HIDDEN_AXIS_VALUES
		or any(values[index] != upstream.HIDDEN_AXIS_VALUES[attribute] for values in wanted.values())
	]
