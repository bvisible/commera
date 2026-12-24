# //// Neoffice — added file (no upstream equivalent)
"""The sales behind a report, from the orders of the shop and the till."""

import frappe
from frappe.query_builder.functions import Coalesce


# Upstream read website orders alone here, so an item sold at the till or invoiced at
# the desk showed as dead stock: the stock report counts every sale of the ERP.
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
			is_webshop_order(order) | (order.docstatus == 1),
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
