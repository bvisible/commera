# //// Neoffice — added file (no upstream equivalent)
"""The money a cancelled order still holds, a transfer or cash that no provider sends back: the merchant gives it back,
then records it with Refund. Its page and the merchant's home say it until then."""

import frappe
from frappe.query_builder import Case
from frappe.query_builder.functions import IfNull, Sum
from frappe.utils.data import cint, flt

from commera import refunds
from commera.commera_b2b.customizations import FREED_AMOUNT_FIELD, SALES_ORDER_FIELD
from commera.order_notice import get_money_to_send
from commera.orders import payments, till
from commera.orders.queries import get_permitted_orders_query
from commera.orders.reconciled import build_reconciled_refunds
from commera.orders.refund_offer import read_offer
from commera.orders.sent_refunds import get_sent_refund, read_for_the_order
from commera.sdk import STORE_ORDER_TYPE

SHOWN = 5  # on the home, as its other lists
LOOKED_AT = 30  # an old shop may hold many: the home does not read them all


def complete_refund_status(order_id: str, status: dict) -> dict:
	"""What the order's page tells of its refund to who may record one."""
	# What a provider gave back and the books do not show comes first (sent_refunds.py).
	told = read_for_the_order(order_id, status)
	# Money given back by hand at the counter leaves an open till (till.py).
	if status["manual"] and status["receipt"]:
		told["tills"] = till.offer_give_back(order_id, status["receipt"])
	asks = not told.keys() & {"sent_by", "doubt"}
	if asks:
		told.update(read_offer(order_id, status))  # refund_offer.py
	told["to_give_back"] = get_money_to_give_back(order_id, status) if asks else 0
	told["perhaps_given_back"] = told["to_give_back"] and find_payout_in_the_erp(order_id)
	return told


def get_money_to_give_back(name: str, status: dict | None = None) -> float:
	"""Nothing for an order nobody cancelled, nor for one the desk cancelled to write it again: its money is the new one's."""
	order = frappe.db.get_value(
		"Sales Order", name, ["docstatus", "custom_ecommerce_status", "currency"], as_dict=True
	)
	if not refunds.is_cancelled(order):
		return 0
	if order.docstatus == 2 and is_written_again(name):
		return 0
	return flt(
		get_money_to_send(name, status), frappe.get_precision("Sales Order", "grand_total", order.currency)
	)


def is_written_again(name: str) -> bool:
	"""An amended order may be amended in its turn: the payment keeps the name of the first. One a credit note undid carries it
	no more; a draft does, whatever status it copied."""
	names = [name]
	fields = ["name", "docstatus", "custom_ecommerce_status"]
	while names:
		orders = frappe.get_all("Sales Order", {"amended_from": ["in", names]}, fields)
		if any(order.docstatus == 0 or not refunds.is_cancelled(order) for order in orders):
			return True
		names = [order.name for order in orders]
	return False


def find_payout_in_the_erp(name: str) -> str | None:
	"""A payment out to this customer, or a journal entry, that names no order, as the accountant writes one: it may be this
	money, and Refund refuses until it is reconciled."""
	fields = ["customer", "company", "transaction_date", "creation"]
	order = frappe.db.get_value("Sales Order", name, fields, as_dict=True)
	loose = [*refunds.get_loose_payments(order), *refunds.get_loose_journals(order)]
	return next((row.name for row in loose if row.amount < 0), None)


def list_for_the_home() -> dict:
	"""The last cancelled first: old ones the shop settled outside never hide the one of today."""
	found = []
	for order in find_cancelled_orders():
		if not payments.can_record_payment(order.name) or get_sent_refund(order.name):
			continue
		if not (amount := get_money_to_give_back(order.name)):
			continue
		if len(found) == SHOWN:
			return {"orders": found, "more": True}
		found.append({"name": order.name, "customer": order.customer_name, "amount": amount})
		found[-1]["currency"] = order.currency
	return {"orders": found, "more": False}


def find_cancelled_orders() -> list:
	"""Those that may hold money, told in two queries: get_money_to_give_back counts it."""
	orders = [*find_with_a_payment(), *find_with_an_open_credit_note()]
	return sorted(orders, key=lambda order: order.modified, reverse=True)[:LOOKED_AT]


def find_with_a_payment() -> list:
	"""Cancelled before any invoice, its receipts are free again: what they still hold, less what was paid out. One reconciled
	since, or set against another order, holds nothing."""
	order, entry = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Payment Entry")
	reconciled = build_reconciled_refunds(by_reference=False).as_("reconciled")
	received = (entry.unallocated_amount + IfNull(reconciled.amount, 0)) * entry.source_exchange_rate
	# A payout may give back a payment that is no more the order's: it is no refund of the others.
	freed = IfNull(getattr(entry, FREED_AMOUNT_FIELD), 0)
	paid_out = (entry.unallocated_amount - freed) * entry.target_exchange_rate
	left = Sum(Case().when(entry.payment_type == "Receive", received).else_(-paid_out))
	query = (
		get_orders_query()
		.join(entry)
		.on(getattr(entry, SALES_ORDER_FIELD) == order.name)
		.left_join(reconciled)
		.on(reconciled.parent == entry.name)
		.where((order.docstatus == 2) & (entry.docstatus == 1))
		.where(entry.payment_type.isin(["Receive", "Pay"]))
	)
	return group_by_order(query).having(left > refunds.CENT).run(as_dict=True)


def find_with_an_open_credit_note() -> list:
	"""Invoiced, then undone by a credit note: ERPNext keeps the order, closed, and the note owes its money."""
	order = frappe.qb.DocType("Sales Order")
	line, note = frappe.qb.DocType("Sales Invoice Item"), frappe.qb.DocType("Sales Invoice")
	query = (
		get_orders_query()
		.join(line)
		.on(line.sales_order == order.name)
		.join(note)
		.on(note.name == line.parent)
		.where((order.docstatus == 1) & (order.custom_ecommerce_status == "Cancelled"))
		.where((note.docstatus == 1) & (note.is_return == 1) & (note.outstanding_amount < 0))
	)
	return group_by_order(query).run(as_dict=True)


FIELDS = ("name", "customer_name", "currency", "modified")


def get_orders_query():
	return get_permitted_orders_query([*FIELDS], filters=[["order_type", "=", STORE_ORDER_TYPE]])


def group_by_order(query):
	order = frappe.qb.DocType("Sales Order")
	return (
		query.groupby(*(order[field] for field in FIELDS))
		.orderby(order.modified, order=frappe.qb.desc)
		.limit(cint(LOOKED_AT))
	)
