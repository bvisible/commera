# //// Neoffice — added file (no upstream equivalent)
"""The money of an order that no payment of its invoice says: paid on the order itself, or with a gift card. Upstream's list
of customers reads the invoices' payments alone: « none paid » there, « All paid » on the customer's page."""

from collections import Counter
from functools import wraps

import frappe
from frappe.query_builder import Case
from frappe.query_builder.functions import Coalesce, Count, Max, NullIf, Sum
from frappe.utils.data import cint, flt
from pypika import Field, Table
from pypika.terms import ExistsCriterion

from commera.commera_b2b.customizations import SALES_ORDER_FIELD
from commera.commera_loyalty.cart import TAKEN as CARD_TAKEN
from commera.commera_loyalty.orders import JOURNAL as CARD_JOURNAL
from commera.orders.payments import read_paid_orders
from commera.orders.queries import get_permitted_orders_query, is_webshop_order
from commera.orders.reconciled import build_reconciled_refunds
from commera.orders.unpaid_returns import payable_term
from commera.refunds import is_cancelled

PUT_BACK = Field("amount", table=Table("reconciled"))  # see build_reconciled_query
# What the page of a customer reads of an order beside upstream's fields: see lifecycle.owes_no_delivery and is_cancelled.
ORDER_FIELDS = ("skip_delivery_note", "custom_ecommerce_status")


def leave_cancelled(orders: list) -> list:
	"""An order its credit note cancelled stays submitted in the ERP: upstream leaves out the documents cancelled there."""
	return [order for order in orders if not is_cancelled(order)]


def get_orders_paid_ahead():
	"""The orders paid whole before they are billed, a gift card's part included, as a subquery: that money
	is the order's own. ERPNext moves it to the invoice, once there is one."""
	order, reference = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Payment Entry Reference")
	payment = frappe.qb.DocType("Payment Entry")

	def in_order_currency(amount):
		base = amount * Coalesce(NullIf(payment.source_exchange_rate, 0), 1)
		same = payment.paid_from_account_currency == order.currency
		return Case().when(same, amount).else_(base / Coalesce(NullIf(order.conversion_rate, 0), 1))

	ahead = build_order_advances_query().join(order).on(order.name == reference.reference_name)
	rows = (
		ahead.select(
			order.name.as_("order_name"), in_order_currency(reference.allocated_amount).as_("amount")
		)
		.union_all(build_detached_query().select(order.name, in_order_currency(payment.unallocated_amount)))
		.union_all(build_reconciled_query().select(order.name, in_order_currency(PUT_BACK)))
		.as_("paid_ahead")
	)
	query = frappe.qb.from_(order).join(rows).on(rows.order_name == order.name)
	left = payable_term(order)
	if frappe.get_meta("Sales Order").has_field(CARD_JOURNAL):
		journal = frappe.qb.DocType("Journal Entry")
		booked = (journal.name == order[CARD_JOURNAL]) & (journal.docstatus == 1)
		query = query.left_join(journal).on(booked)
		left -= Case().when(journal.name.isnotnull(), Coalesce(order[CARD_TAKEN], 0)).else_(0)
	return query.select(order.name).groupby(order.name).having(Sum(rows.amount) >= Max(left) - 0.05)


def build_order_advances_query():
	"""orders.build_order_receipts_query, for the payments that point at the order: nothing selected yet."""
	reference, payment = frappe.qb.DocType("Payment Entry Reference"), frappe.qb.DocType("Payment Entry")
	return (
		frappe.qb.from_(reference)
		.join(payment)
		.on(reference.parent == payment.name)
		.where((payment.docstatus == 1) & (payment.payment_type == "Receive"))
		.where((reference.reference_doctype == "Sales Order") & (reference.allocated_amount > 0))
	)


def build_detached_query():
	"""The payments ERPNext took off a cancelled invoice, beside the order whose name they keep: what they hold is still that
	order's money (orders.payments reads it so). Nothing selected yet."""
	order, payment = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Payment Entry")
	reference, line = frappe.qb.DocType("Payment Entry Reference"), frappe.qb.DocType("Sales Invoice Item")
	still_on_it = (
		frappe.qb.from_(reference)
		.left_join(line)
		.on((reference.reference_doctype == "Sales Invoice") & (line.parent == reference.reference_name))
		.select(reference.name)
		.where(reference.parent == payment.name)
		.where((reference.reference_name == order.name) | (line.sales_order == order.name))
	)
	return (
		frappe.qb.from_(payment)
		.join(order)
		.on(order.name == payment[SALES_ORDER_FIELD])
		.where((payment.docstatus == 1) & (payment.payment_type == "Receive"))
		.where((payment.unallocated_amount > 0) & ExistsCriterion(still_on_it).negate())
	)


def build_reconciled_query():
	"""What a refund took off a receipt once the accountant reconciled the two, beside the order the receipt names: `PUT_BACK`
	is the order's money still, the refund being taken off it apart (orders/reconciled.py). Nothing selected yet."""
	order, payment = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Payment Entry")
	reconciled = build_reconciled_refunds(by_reference=True).as_("reconciled")
	return (
		frappe.qb.from_(payment)
		.join(order)
		.on(order.name == payment[SALES_ORDER_FIELD])
		.join(reconciled)
		.on(reconciled.parent == payment.name)
		.where((payment.docstatus == 1) & (payment.payment_type == "Receive"))
	)


def get_orders_paid_by_card(*, whole=True):
	"""The orders a gift card sold without VAT paid, wholly or in part, as a subquery: it pays by journal
	(commera_loyalty), so no Payment Entry says it."""
	order, journal = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Journal Entry")
	query = frappe.qb.from_(order).select(order.name)
	if not frappe.get_meta("Sales Order").has_field(CARD_JOURNAL):
		return query.where(order.name.isnull())
	return (
		query.join(journal)
		.on(journal.name == order[CARD_JOURNAL])
		.where(journal.docstatus == 1)
		.where(order[CARD_TAKEN] >= payable_term(order) - 0.01 if whole else order[CARD_TAKEN] > 0)
	)


def is_not_paid_elsewhere(sales_order):
	"""For the « Unpaid » tab. An unpaid order whose goods came back is not told apart here: build_order_tab files it before."""
	return sales_order.name.notin(get_orders_paid_by_card()) & sales_order.name.notin(get_orders_paid_ahead())


def count_card_orders_too(build_paid_count):
	"""On upstream's count of a customer's paid orders, which reads receipts; the money of a gift card came in when the card was
	sold. Two counts, not one with an OR: that one took 90 s on 500 customers."""

	@wraps(build_paid_count)
	def build(customer):
		from commera.api.admin.customer_payments import build_order_count_among  # imports this file

		sales_order, card_orders = frappe.qb.DocType("Sales Order"), get_orders_paid_by_card(whole=False)
		by_card = build_order_count_among(customer, card_orders).where(is_webshop_order(sales_order))
		given_back = read_given_back_card_orders()
		if given_back:
			by_card = by_card.where(sales_order.name.notin(list(given_back)))
		paid = build_paid_count(customer).where(sales_order.name.notin(card_orders))
		return Coalesce(paid, 0) + Coalesce(by_card, 0)

	return build


def leave_card_orders(refunded, receipts):
	"""Upstream's refunded orders: what a gift card paid of one may stand, read_card_orders_batch counts those."""
	return refunded.where(receipts.order_name.notin(get_orders_paid_by_card(whole=False)))


def tell_card_orders(rows) -> None:
	"""On the customers of the list: how many of their orders a gift card paid."""
	card_orders = read_card_orders_batch([row.name for row in rows])
	for row in rows:
		row.paid_by_card, given_back = card_orders.get(row.name, (0, 0))
		row.refunded_order_count += given_back


def tell_card_orders_of(customer: str, summary: dict) -> None:
	"""tell_card_orders, for the customer an order shows."""
	summary["paid_by_card"], given_back = read_card_orders_batch([customer]).get(customer, (0, 0))
	summary["refunded_orders"] += given_back


def read_card_orders_batch(customer_names: list[str]) -> dict[str, tuple[int, int]]:
	"""`(paid, given back)` for a page of customers: the orders a gift card paid, wholly or in part. The
	list said « none paid » where the customer's page said « All paid »."""
	sales_order = frappe.qb.DocType("Sales Order")
	rows = (
		get_permitted_orders_query([sales_order.customer, Count(sales_order.name).as_("count")])
		.where(is_webshop_order(sales_order))
		.where(sales_order.customer.isin(customer_names or [""]))
		.where(sales_order.name.isin(get_orders_paid_by_card(whole=False)))
		.groupby(sales_order.customer)
	).run(as_dict=True)
	given_back = Counter(read_given_back_card_orders(customer_names).values()) if rows else {}
	return {
		row.customer: (cint(row.count) - given_back.get(row.customer, 0), given_back.get(row.customer, 0))
		for row in rows
	}


def read_given_back_card_orders(customer_names: list[str] | None = None) -> dict[str, str]:
	"""{order: customer}: what a gift card and the money paid went back whole. SQL cannot say it, what a
	card got back is read in its own ledger: only the few such orders with a credit note are read here."""
	from commera.api.admin.customer_payments import get_permitted_payment_names  # imports this file

	sales_order, line = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Sales Invoice Item")
	note = frappe.qb.DocType("Sales Invoice")
	credited = (
		frappe.qb.from_(line)
		.join(note)
		.on(note.name == line.parent)
		.select(line.sales_order)
		.where((note.docstatus == 1) & (note.is_return == 1) & line.sales_order.notnull())
	)
	query = (
		get_permitted_orders_query([sales_order.name, sales_order.customer])
		.where(is_webshop_order(sales_order))
		.where(sales_order.name.isin(get_orders_paid_by_card(whole=False)))
		.where(sales_order.name.isin(credited))
	)
	if customer_names is not None:
		query = query.where(sales_order.customer.isin(customer_names or [""]))
	rows = query.run(as_dict=True)
	paid = read_paid_orders([row.name for row in rows], permitted_payments=get_permitted_payment_names())
	return {
		row.name: row.customer
		for row in rows
		if row.name in paid and flt(paid[row.name].base_received) <= flt(paid[row.name].base_refunded)
	}


def get_average_order(totals: dict, paid: list) -> float | None:
	"""What each paid order brought, a gift card's part included, which is no money received."""
	if not paid:
		return None
	return sum(flt(totals[name].base_received) - flt(totals[name].base_refunded) for name in paid) / len(paid)


def add_advances(allocations, *, by_order=False, customers=None):
	"""The money paid on the order itself, or taken off its cancelled invoice, beside what was paid on its invoices."""
	reference, receipt = frappe.qb.DocType("Payment Entry Reference"), frappe.qb.DocType("Payment Entry")
	order = frappe.qb.DocType("Sales Order")
	ahead = build_order_advances_query().join(order).on(reference.reference_name == order.name)
	rate = Coalesce(NullIf(receipt.source_exchange_rate, 0), 1)
	for query, amount in (
		(ahead, reference.allocated_amount),
		(build_detached_query(), receipt.unallocated_amount),
		(build_reconciled_query(), PUT_BACK),
	):
		query = narrow_to_webshop(query, customers).select(
			receipt.name.as_("receipt"), (amount * rate).as_("base_amount")
		)
		allocations = allocations.union_all(query.select(order.name.as_("order_name")) if by_order else query)
	return allocations.as_("receipt_rows")


def narrow_to_webshop(query, customers):
	"""The same limits as customer_payments.build_webshop_order_receipts_query."""
	from commera.api.admin.customer_payments import get_permitted_payment_names  # imports this file

	sales_order, payment_entry = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Payment Entry")
	query = (
		query.where(payment_entry.name.isin(get_permitted_payment_names()))
		.where(sales_order.name.isin(get_permitted_orders_query(["name"])))
		.where(is_webshop_order(sales_order))
	)
	if customers:
		query = query.where(payment_entry.party_type == "Customer").where(payment_entry.party.isin(customers))
	return query
