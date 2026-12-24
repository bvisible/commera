# //// Neoffice — added file (no upstream equivalent)
"""An order nobody paid whose goods came back, and a bill credited to be written again: `orders.payments` asks here what
the order still awaits. Upstream knows the return of goods that were paid, and no other."""

import frappe
from frappe.query_builder import Case
from frappe.query_builder.functions import NullIf, Sum
from frappe.utils.data import cstr, flt

from commera.orders.packages import payable_total
from commera.refunds import is_cancelled


def never_charged(order, totals) -> bool:
	"""Cancelled, by a credit note too, or all its goods came back before it was paid."""
	if totals and totals.received:
		return False
	return bool(is_cancelled(order) or (totals and totals.get("given_back")))


def less_billed_again(credited: dict[str, float]) -> dict[str, float]:
	"""`credited` of neo_payments.read_credited_off, less what was only credited to be billed again."""
	for order, again in read_billed_again(list(credited)).items():
		credited[order] -= again
		if credited[order] < 0.01:
			del credited[order]
	return credited


def read_billed_again(order_names: list[str]) -> dict[str, float]:
	"""{order: what its invoices ask beyond its price}: a bill credited to be written again took nothing
	off the order, which read as 0 to pay under an invoice nobody had paid."""
	if not order_names:
		return {}
	order, line = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Sales Invoice Item")
	invoice = frappe.qb.DocType("Sales Invoice")
	price = [order.name, order.net_total, order.grand_total, order.rounded_total, order.rounding_adjustment]
	rows = (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.join(order)
		.on(order.name == line.sales_order)
		.select(*price, order.disable_rounded_total, Sum(line.net_amount).as_("billed"))
		# The invoices' own totals: one written again in part has its own taxes, and may leave the shipping out.
		.select(
			Sum(payable_term(invoice) * line.base_net_amount / NullIf(invoice.base_net_total, 0)).as_("asked")
		)
		.where((invoice.docstatus == 1) & (invoice.is_return == 0) & order.name.isin(order_names))
		.groupby(*price, order.disable_rounded_total)
	).run(as_dict=True)
	again = {
		cstr(row.name): flt(row.asked) - payable_total(row)
		for row in rows
		if flt(row.net_total) and flt(row.billed) > flt(row.net_total) * 1.005
	}
	still_open = read_open_notes(list(again))
	return {name: max(amount - still_open.get(name, 0), 0) for name, amount in again.items()}


def payable_term(document):
	"""The SQL twin of packages.payable_total."""
	rounded = (document.disable_rounded_total == 0) & (document.rounded_total != 0)
	return Case().when(rounded, document.rounded_total).else_(document.grand_total)


def read_open_notes(order_names: list[str]) -> dict[str, float]:
	"""{order: what its credit notes still hold}: matched with no invoice yet, that part is in no `credited`."""
	if not order_names:
		return {}
	note, line = frappe.qb.DocType("Sales Invoice"), frappe.qb.DocType("Sales Invoice Item")
	rate = Case().when(note.party_account_currency == note.currency, 1).else_(note.conversion_rate)
	share = line.base_net_amount / note.base_net_total
	rows = (
		frappe.qb.from_(line)
		.join(note)
		.on(note.name == line.parent)
		.select(line.sales_order, Sum(-note.outstanding_amount / rate * share))
		.where((note.docstatus == 1) & (note.is_return == 1) & (note.outstanding_amount < 0))
		.where((note.base_net_total != 0) & line.sales_order.isin(order_names))
		.groupby(line.sales_order)
	).run()
	return {cstr(name): flt(held) for name, held in rows}


def get_owing_orders(names=None, *, left_over=0):
	"""The orders with an invoice not paid in full (more than `left_over`), among `names` when given, as a subquery."""
	line, invoice = frappe.qb.DocType("Sales Invoice Item"), frappe.qb.DocType("Sales Invoice")
	return (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(line.sales_order)
		.where(line.sales_order.isin(names) if names else line.sales_order.notnull())
		.where((invoice.docstatus == 1) & (invoice.is_return == 0) & (invoice.outstanding_amount > left_over))
	)


def find_given_back(order_names, allocated_by_order: dict, zero_due: set, reads_payments: bool) -> set[str]:
	"""read_given_back_orders, for the orders nobody paid. One that asked for nothing keeps its own word, and who reads no
	payment is not told."""
	if not reads_payments:
		return set()
	settled = zero_due | {name for name, allocated in allocated_by_order.items() if allocated.received > 0}
	return read_given_back_orders([cstr(name) for name in order_names if cstr(name) not in settled])


def read_given_back_orders(order_names) -> set[str]:
	"""Among these unpaid orders, those whose goods all came back and whose own credit notes took their
	whole price off the invoice: they await nothing. Any other way to settle a bill says someone paid."""
	from commera.orders.neo_payments import read_credited_off  # imports this file

	if not order_names:
		return set()
	order, parcel = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Delivery Note Item")
	totals = [order.grand_total, order.rounded_total, order.rounding_adjustment, order.disable_rounded_total]
	returned = Sum(Case().when(parcel.qty < 0, -parcel.qty).else_(0))
	came_back = (
		frappe.qb.from_(order)
		.join(parcel)
		.on(parcel.against_sales_order == order.name)
		.select(order.name, *totals)
		.where((order.docstatus == 1) & (parcel.docstatus == 1) & order.name.isin(order_names))
		# Two credit notes rounded each to 5 centimes leave as much on the invoice.
		.where(order.name.notin(get_owing_orders(order_names, left_over=0.05)))
		.groupby(order.name, *totals, order.total_qty)
		# What was ordered and never sent is still to send, and to pay.
		.having((Sum(parcel.qty) <= 0) & (returned > 0) & (returned >= order.total_qty - 0.001))
	).run(as_dict=True)
	taken_off = read_credited_off([row.name for row in came_back], own=True)
	return {cstr(row.name) for row in came_back if flt(taken_off.get(row.name)) >= payable_total(row) - 0.05}
