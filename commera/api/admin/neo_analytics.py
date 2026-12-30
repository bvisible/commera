# //// Neoffice — added file (no upstream equivalent): what our shops ask of Commera's reports (api/admin/analytics.py).
"""The orders of one shop among several, the stock report over every sale and every warehouse, and the checkout stage of the
funnel. Commera reads website orders alone in its stock report: an item sold at the till, or invoiced at the desk, was dead
stock."""

import frappe
from frappe.query_builder.functions import Coalesce, Max, NullIf, Sum
from frappe.utils.data import flt
from pypika.terms import Criterion

from commera import shop
from commera.analytics.queries import STAGES_REACHED_BY
from commera.neo_order_access import is_no_exchange
from commera.webshop_catalog.stock import get_shop_bins, get_store_warehouses


def sold_by(website_profile: str) -> Criterion:
	"""The orders of the shop `website_profile`; every order when none is named."""
	return Criterion.all(shop.get_order_filters(website_profile))


def with_checkouts(rows):
	"""The storefront events, a purchase counted as a checkout too: its page may have said nothing (STAGES_REACHED_BY)."""
	for row in rows:
		for event in STAGES_REACHED_BY.get(row[2], (row[2],)):
			yield (*row[:2], event, *row[3:])


def build_sale_queries() -> list[tuple]:
	"""(query, line table, date) per document a sale can start on, so each sale counts once: its order,
	else its delivery note, else its invoice. A till invoice counts until it is consolidated."""
	from commera.orders.queries import is_webshop_order

	order = frappe.qb.DocType("Sales Order")
	order_line = frappe.qb.DocType("Sales Order Item")
	note = frappe.qb.DocType("Delivery Note")
	note_line = frappe.qb.DocType("Delivery Note Item")
	invoice = frappe.qb.DocType("Sales Invoice")
	invoice_line = frappe.qb.DocType("Sales Invoice Item")
	till = frappe.qb.DocType("POS Invoice")
	till_line = frappe.qb.DocType("POS Invoice Item")

	def lines_of(parent, line, sold_on, is_a_sale) -> tuple:
		query = frappe.qb.from_(parent).join(line).on(line.parent == parent.name).where(is_a_sale)
		return query, line, sold_on

	return [
		# A website order counts while still a draft, as everywhere in the back office.
		lines_of(
			order,
			order_line,
			order.transaction_date,
			is_webshop_order(order) | ((order.docstatus == 1) & is_no_exchange(order)),
		),
		lines_of(
			note,
			note_line,
			note.posting_date,
			(note.docstatus == 1)
			& (note.is_return == 0)
			& (Coalesce(note_line.against_sales_order, "") == "")
			& (Coalesce(note_line.against_sales_invoice, "") == ""),
		),
		lines_of(
			invoice,
			invoice_line,
			invoice.posting_date,
			(invoice.docstatus == 1)
			& (invoice.is_return == 0)
			& (Coalesce(invoice_line.sales_order, "") == "")
			& (Coalesce(invoice_line.delivery_note, "") == ""),
		),
		lines_of(
			till,
			till_line,
			till.posting_date,
			(till.docstatus == 1)
			& (till.is_return == 0)
			& (Coalesce(till.consolidated_invoice, "") == "")
			& (Coalesce(till_line.sales_order, "") == ""),
		),
	]


def read_sales(window_start, to_date, item_codes):
	"""Window units and lifetime last_sold per item_code over every sale, in stock units, without a giant IN (...) list."""
	if not item_codes:
		return {}, {}

	wanted = set(item_codes)
	units, last_sold = {}, {}
	for query, line, sold_on in build_sale_queries():
		query = (
			query.select(
				line.item_code,
				Sum(frappe.qb.terms.Case().when(sold_on >= window_start, line.stock_qty).else_(0)),
				Max(sold_on),
			)
			.where(sold_on <= to_date)
			.groupby(line.item_code)
		)
		if len(wanted) <= 50:
			query = query.where(line.item_code.isin(list(wanted)))
		for item_code, sold_in_window, last_day in query.run():
			if item_code not in wanted:
				continue
			units[item_code] = units.get(item_code, 0) + flt(sold_in_window)
			last_sold[item_code] = max(last_sold.get(item_code) or last_day, last_day)
	return (
		{code: {"units": qty} for code, qty in units.items() if qty > 0},
		{code: {"last_sold": day} for code, day in last_sold.items()},
	)


def read_stock_rows() -> list[tuple]:
	"""read_inventory_report_rows, over every warehouse of the store (a group counts them all), summed per item."""
	warehouse = frappe.get_cached_value("Commera Settings", "Commera Settings", "ecommerce_warehouse")
	warehouses = get_store_warehouses(warehouse)
	csi = frappe.qb.DocType("Color Size Item")
	sav = frappe.qb.DocType("Style Attribute Variant")
	tpl = frappe.qb.DocType("Item").as_("tpl_item")
	bin_dt = get_shop_bins(warehouses or [""])
	product_expr = Coalesce(NullIf(tpl.item_name, ""), sav.item_style)
	option_expr = Coalesce(NullIf(sav.attribute_value, ""), sav.display_name)
	stock_expr = Coalesce(bin_dt.actual_qty, 0) if warehouses else frappe.qb.terms.ValueWrapper(0)
	query = (
		frappe.qb.from_(csi)
		.join(sav)
		.on(sav.name == csi.parent)
		.left_join(tpl)
		.on(tpl.name == sav.item_style)
		.where((csi.parenttype == "Style Attribute Variant") & (Coalesce(csi.item_code, "") != ""))
	)
	if warehouses:
		query = query.left_join(bin_dt).on(bin_dt.item_code == csi.item_code)
	return query.select(csi.item_code, product_expr, sav.item_style, option_expr, stock_expr).run()
