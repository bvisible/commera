# //// Neoffice — added file (no upstream equivalent)
"""The orders of the store as a file: the ones on screen, or those of a period, a row per order or per item. The same
orders, words and rights as the Orders screen (orders.get_orders)."""

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils.csvutils import UnicodeWriter
from frappe.utils.data import cint, cstr, flt, getdate

from commera.api.admin.neo_orders import narrow_orders, narrow_to_tab
from commera.api.admin.orders import (
	ORDER_ROW_FIELDS,
	ORDER_SORT_FIELDS,
	get_order_row,
)
from commera.compat import build_dated_xlsx
from commera.list_query import get_list_order_by
from commera.orders import store_returns
from commera.orders.lifecycle import read_order_lifecycles
from commera.orders.payments import payment_read_scope, read_paid_orders
from commera.orders.queries import get_permitted_orders_query

# One file is made while the merchant waits: past this, a shorter period.
EXPORT_LIMIT = 10_000
BATCH = 500
# The date's column, in both files.
DATE_COLUMN = 1


@frappe.whitelist()
@frappe.read_only()
def get_export_count(from_date: str, to_date: str) -> dict:
	"""How many orders a period holds, before the file is asked for."""
	frappe.has_permission("Sales Order", ptype="read", throw=True)
	filters, or_filters = narrow_orders(conditions=get_period(from_date, to_date))
	return {"count": count_orders(filters, or_filters), "limit": EXPORT_LIMIT}


@frappe.whitelist()
@frappe.read_only()
def download_orders(
	per: str = "order",
	file_format: str = "xlsx",
	from_date: str | None = None,
	to_date: str | None = None,
	status: str | None = None,
	stage: str | None = None,
	search: str | None = None,
	conditions: list | str | None = None,
	sort_by: str = "date",
	sort_order: str = "desc",
) -> None:
	"""A period (`from_date`, `to_date`), or else what the Orders screen shows: `status`, `stage`, `search`,
	`conditions` and the sort are the ones of get_orders. `per` is "order" or "item"; `file_format` "xlsx" or "csv"."""
	frappe.has_permission("Sales Order", ptype="read", throw=True)
	if per not in ("order", "item") or file_format not in ("xlsx", "csv"):
		frappe.throw(_("This file cannot be made."))
	order_by = get_list_order_by(ORDER_SORT_FIELDS, sort_by, sort_order)
	if from_date or to_date:
		filters, or_filters = narrow_orders(conditions=get_period(from_date, to_date))
		name = f"{_('Orders')} {getdate(from_date)} {getdate(to_date)}"
	else:
		filters, or_filters = narrow_orders(search, conditions)
		filters.extend(narrow_to_tab(status, stage))
		name = f"{_('Orders')} {getdate()}"
	if count_orders(filters, or_filters) > EXPORT_LIMIT:
		frappe.throw(_("One file holds {0} orders at most: choose a shorter period.").format(EXPORT_LIMIT))

	orders = frappe.get_list(
		"Sales Order",
		filters=filters,
		or_filters=or_filters,
		fields=[*ORDER_ROW_FIELDS, "contact_email", "net_total", "total_taxes_and_charges"],
		order_by=order_by,
		limit_page_length=0,
	)
	rows = [get_order_columns() if per == "order" else get_item_columns()]
	for start in range(0, len(orders), BATCH):
		batch = orders[start : start + BATCH]
		rows += get_order_lines(batch) if per == "order" else get_item_lines(batch)
	if file_format == "xlsx":
		build_dated_xlsx(rows, name, DATE_COLUMN)
	else:
		build_csv_response(rows, name)


def get_period(from_date: str | None, to_date: str | None) -> list:
	if not from_date or not to_date or getdate(from_date) > getdate(to_date):
		frappe.throw(_("Choose the first and the last day of the period."))
	return [["transaction_date", "between", [cstr(getdate(from_date)), cstr(getdate(to_date))]]]


def count_orders(filters: list, or_filters: list | None) -> int:
	query = get_permitted_orders_query([Count("*")], filters=filters, or_filters=or_filters)
	return cint(query.run()[0][0])


def build_csv_response(rows: list[list], name: str) -> None:
	# Frappe's writer: a name typed to be run by the spreadsheet as a formula is only read.
	writer = UnicodeWriter()
	for row in rows:
		writer.writerow(row)
	frappe.response["filename"] = f"{name}.csv"
	# The mark tells a spreadsheet the accents are UTF-8.
	frappe.response["filecontent"] = writer.getvalue().encode("utf-8-sig")
	frappe.response["type"] = "binary"


def get_order_columns() -> list[str]:
	return [
		_("Order number"),
		_("Date"),
		_("Customer"),
		_("Email"),
		_("Payment method"),
		_("Payment"),
		_("Shipping"),
		_("Units"),
		_("Net Total"),
		_("Total Taxes and Charges"),
		_("Total"),
		_("Refunded"),
		_("Currency"),
	]


def get_order_lines(orders: list) -> list[list]:
	screen, refunded = read_screen_rows(orders)
	return [
		[
			order.name,
			order.transaction_date,
			row["customer"] or "",
			order.contact_email or "",
			row["payment_method"] or "",
			row["payment_state"]["label"],
			row["shipping"],
			flt(order.total_qty),
			flt(order.net_total),
			flt(order.total_taxes_and_charges),
			flt(row["total"]),
			refunded.get(order.name, 0.0),
			order.currency,
		]
		for order, row in zip(orders, screen, strict=True)
	]


def get_item_columns() -> list[str]:
	return [
		_("Order number"),
		_("Date"),
		_("Customer"),
		_("Payment"),
		_("Shipping"),
		_("Item Code"),
		_("Item Name"),
		_("Quantity"),
		_("Delivered"),
		_("UOM"),
		_("Rate"),
		_("Amount"),
		_("Currency"),
	]


def get_item_lines(orders: list) -> list[list]:
	screen, _refunded = read_screen_rows(orders)
	items = {}
	for item in frappe.get_all(
		"Sales Order Item",
		filters={"parent": ["in", [order.name for order in orders]], "parenttype": "Sales Order"},
		fields=["parent", "item_code", "item_name", "qty", "delivered_qty", "uom", "rate", "amount"],
		order_by="idx asc",
	):
		items.setdefault(item.parent, []).append(item)
	return [
		[
			order.name,
			order.transaction_date,
			row["customer"] or "",
			row["payment_state"]["label"],
			row["shipping"],
			item.item_code or "",
			item.item_name or "",
			flt(item.qty),
			flt(item.delivered_qty),
			item.uom or "",
			flt(item.rate),
			flt(item.amount),
			order.currency,
		]
		for order, row in zip(orders, screen, strict=True)
		for item in items.get(order.name, [])
	]


def read_screen_rows(orders: list) -> tuple[list[dict], dict[str, float]]:
	"""What the list says of these orders, in its words, and what was given back on each."""
	names = [order.name for order in orders]
	lifecycles = read_order_lifecycles(names)
	paid_orders = read_paid_orders(names, orders=orders, permitted_payments=payment_read_scope())
	return_states = store_returns.read_row_states(names)
	rows = []
	for order in orders:
		key = cstr(order.name)
		row = get_order_row(order, lifecycles.get(key), paid_orders, flt(order.total_qty))
		row["shipping"] = (return_states.get(key) or row["state"])["label"]
		rows.append(row)
	return rows, {name: flt(paid.refunded) for name, paid in paid_orders.items()}
