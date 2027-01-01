# //// Neoffice — added file (no upstream equivalent)
"""What the page of a product sets beyond upstream's fields: its texts, how it sells, its photos' words, a used unit of it."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.catalog.product_media import save_photo
from commera.catalog.product_sheet import read_specifications, save_sheet, search_products
from commera.catalog.product_used import sell_used_unit as put_used_unit_on_sale
from commera.platform.request_keys import run_once_per_request_key
from commera.search.spellings import anywhere
from commera.stock_receipt import takes_serial_numbers


@frappe.whitelist(methods=["POST"])
def save_product_sheet(item_template: str, sheet: dict | str):
	frappe.has_permission("Item", doc=item_template, ptype="write", throw=True)
	sheet = frappe.parse_json(sheet)
	if not isinstance(sheet, dict) or not sheet:
		frappe.throw(_("There is nothing to save."))
	save_sheet(item_template, sheet)
	return {"name": item_template}


@frappe.whitelist()
@frappe.read_only()
def search_sheet_products(
	search_text: str | None = None, left_out: str | None = None, with_specifications: bool | int = False
) -> list[dict]:
	frappe.has_permission("Item", ptype="read", throw=True)
	return search_products(cstr(search_text), left_out, bool(cint(with_specifications)))


@frappe.whitelist()
@frappe.read_only()
def get_product_specifications(item_template: str) -> list[dict]:
	"""To copy them on another product."""
	frappe.has_permission("Item", doc=item_template, ptype="read", throw=True)
	return read_specifications(item_template)


@frappe.whitelist()
@frappe.read_only()
def get_brand_choices(search_text: str | None = None) -> list[dict]:
	frappe.has_permission("Item", ptype="read", throw=True)
	asked = anywhere("Brand", cstr(search_text), ("name",)) if search_text else None
	names = frappe.get_all("Brand", or_filters=asked, pluck="name", order_by="name asc", limit=100)
	return [{"label": name, "value": name} for name in names]


@frappe.whitelist(methods=["POST"])
def save_product_photo(
	style_attribute_variant: str,
	file_url: str,
	description: str | None = None,
	focus: str | None = None,
	replaced_by: str | None = None,
):
	"""Say what a photo shows, choose the point a crop keeps, or put another photo in its place."""
	return save_photo(style_attribute_variant, file_url, description, focus, replaced_by)


@frappe.whitelist()
@frappe.read_only()
def get_used_unit_choices() -> dict:
	"""What the window that sells a used unit may ask on this site."""
	frappe.has_permission("Item", ptype="read", throw=True)
	return {"serial_number": takes_serial_numbers()}


@frappe.whitelist(methods=["POST"])
def sell_used_unit(
	item_code: str,
	grade: str,
	price: float | str,
	cost: float | str,
	defects: list | str | None = None,
	guarantee_months: int | str = 0,
	serial_no: str | None = None,
	contents: list | str | None = None,
	request_key: str | None = None,
):
	"""Put one used unit of a product on sale: its item, its page, its piece of stock."""
	asked = [item_code, grade, cstr(price), cstr(cost), defects, cstr(guarantee_months), serial_no, contents]
	return run_once_per_request_key(
		"product_sheet.sell_used_unit",
		request_key,
		asked,
		lambda: put_used_unit_on_sale(
			item_code, grade, price, cost, defects, guarantee_months, serial_no, contents
		),
	)
