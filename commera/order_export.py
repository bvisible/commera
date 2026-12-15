# //// Neoffice — added file (no upstream equivalent)
"""The shopper's order as an .xlsx (`commera_order_export`): one sheet, a header row, a row per line, then
a summary. Only the shopper who placed the order downloads it, and no staff field reaches the file."""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import flt, formatdate
from frappe.utils.xlsxutils import build_xlsx_response

from commera.order_access import OWNER_ACCESS, get_order_access
from commera.shop_themes.orders_view import build_order_detail_view
from commera.webshop_catalog.keys import is_on

DOWNLOAD_METHOD = "commera.api.storefront.orders.download_order_xlsx"


def get_download_url(name: str) -> str:
	return f"/api/method/{DOWNLOAD_METHOD}?{urlencode({'name': name})}"


def download_order_xlsx(name: str) -> None:
	"""Put the spreadsheet of the shopper's own order in the response."""
	if not is_on("order_export") or frappe.session.user == "Guest":
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	if get_order_access(name) != OWNER_ACCESS:
		frappe.throw(_("Order {0} not found").format(name), frappe.DoesNotExistError)
	order = frappe.get_doc("Sales Order", name)
	status = build_order_detail_view(name)["badge"]["label"]
	build_xlsx_response(get_order_rows(order, status), order.name)


def get_order_rows(order, status: str) -> list[list]:
	"""The rows of the sheet, header first; the status and the total read as they do on the order page."""
	codes = [row.item_code for row in order.items]
	attributes, attribute_names = {}, []
	for row in frappe.get_all(
		"Item Variant Attribute",
		filters={"parent": ["in", codes]},
		fields=["parent", "attribute", "attribute_value"],
		order_by="idx asc",
	):
		attributes.setdefault(row.parent, {})[row.attribute] = row.attribute_value
		if row.attribute not in attribute_names:
			attribute_names.append(row.attribute)
	barcodes = {}
	for row in frappe.get_all(
		"Item Barcode", filters={"parent": ["in", codes]}, fields=["parent", "barcode"], order_by="idx asc"
	):
		barcodes.setdefault(row.parent, row.barcode)

	columns = [
		_("Item Code"),
		_("Item Name"),
		*[_(name) for name in attribute_names],
		_("Barcode"),
		_("Quantity"),
		_("UOM"),
		_("Rate"),
		_("Amount"),
	]
	lines = [
		[
			row.item_code,
			row.item_name,
			*[attributes.get(row.item_code, {}).get(name, "") for name in attribute_names],
			barcodes.get(row.item_code, ""),
			flt(row.qty),
			row.uom or row.stock_uom or "",
			flt(row.rate),
			flt(row.amount),
		]
		for row in order.items
	]
	pad = [""] * (len(columns) - 2)
	summary = [
		[],
		[_("Order number"), order.name, *pad],
		[_("Date"), formatdate(order.transaction_date) if order.transaction_date else "", *pad],
		[_("Customer"), order.customer_name or "", *pad],
		[_("Status"), status, *pad],
		[_("Currency"), order.currency or "", *pad],
		[_("Net Total"), flt(order.net_total), *pad],
		[_("Total Taxes and Charges"), flt(order.total_taxes_and_charges), *pad],
		*([[_("Rounding Adjustment"), flt(order.rounding_adjustment), *pad]] if order.rounded_total else []),
		[_("Grand Total"), flt(order.rounded_total or order.grand_total), *pad],
	]
	return [columns, *lines, *summary]
