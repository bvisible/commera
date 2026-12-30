# //// Neoffice — added file (no upstream equivalent)
"""What an order has been credited: the notes, their journals, the sales an invoice shares."""

from collections import defaultdict
from functools import reduce
from operator import or_

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils import create_batch
from frappe.utils.data import cstr, flt

from commera.commera_loyalty.returns import GIVES_BACK
from commera.neo_order_access import read_exchange_dues
from commera.orders import early_discount
from commera.orders.unpaid_returns import less_billed_again


def read_exchanged(order_names) -> set[str]:
	"""The orders of a new item with nothing to pay: nobody pays them, the credit note of the first one does (exchanges.py)."""
	return {name for name, due in read_exchange_dues(order_names).items() if not due}


def add_hours(refunds: list[dict]) -> list[dict]:
	"""`at`, the hour each refund was recorded: its day alone put it under everything else of that day in the activity.
	What went back on a gift card, no Payment Entry, brings its own."""
	names = [refund["name"] for refund in refunds]
	recorded = frappe.get_all(
		"Payment Entry", filters={"name": ["in", names]}, fields=["name", "creation"], as_list=True
	)
	hours = dict(recorded) if names else {}
	for refund in refunds:
		refund["at"] = cstr(hours.get(refund["name"]) or refund.get("at") or refund["date"])
	return refunds


def any_of(criteria):
	"""Criterion.any, the same SQL to the letter, but halved again and again: written one in the other, as pypika chains
	them, the conditions of a year of receipts go past Python's recursion limit."""
	criteria = list(criteria)
	while len(criteria) > 1:
		criteria = [reduce(or_, pair) for pair in create_batch(criteria, 2)]
	return criteria[0]


def read_taken_off(
	invoice_names: list[str], *, own: bool = False, whole: bool | None = None
) -> dict[str, float]:
	"""{invoice: what credit notes took off it, themselves or by a journal, less the points and card they
	gave back unless `whole`}, in its currency. `own`: its own returns alone: the credit of another sale paid for it."""
	whole = own if whole is None else whole
	if not invoice_names:
		return {}
	ledger = frappe.qb.DocType("Payment Ledger Entry")
	note, journal = frappe.qb.DocType("Sales Invoice").as_("note"), frappe.qb.DocType("Journal Entry")
	# the journal of commera_loyalty/returns.py puts back on the invoice what the card and points took.
	by_credit = (note.is_return == 1) | (journal.voucher_type == "Credit Note")
	if not whole and frappe.get_meta("Journal Entry").has_field(GIVES_BACK):
		by_credit |= journal[GIVES_BACK].isnotnull() & (journal[GIVES_BACK] != "")
	taken = (
		frappe.qb.from_(ledger)
		.left_join(note)
		.on((ledger.voucher_type == "Sales Invoice") & (note.name == ledger.voucher_no))
		.left_join(journal)
		.on((ledger.voucher_type == "Journal Entry") & (journal.name == ledger.voucher_no))
		.select(
			ledger.against_voucher_no,
			ledger.voucher_type,
			ledger.voucher_no,
			Sum(ledger.amount_in_account_currency).as_("amount"),
		)
		.where(
			(ledger.against_voucher_type == "Sales Invoice") & ledger.against_voucher_no.isin(invoice_names)
		)
		.where((ledger.delinked == 0) & (ledger.voucher_no != ledger.against_voucher_no))
		.where(by_credit)
		.groupby(ledger.against_voucher_no, ledger.voucher_type, ledger.voucher_no)
	).run(as_dict=True)
	amounts = {}
	for row in drop_the_credit_of_other_sales(taken, whole) if own else taken:
		amounts[row.against_voucher_no] = amounts.get(row.against_voucher_no, 0) + flt(row.amount)
	if not amounts:
		return {}
	# A note's own balance is written against the note itself, and a journal that matched it is there too.
	invoices = frappe.get_all(
		"Sales Invoice",
		filters={"name": ["in", list(amounts)], "is_return": 0},
		fields=["name", "currency", "party_account_currency", "conversion_rate"],
	)
	return {
		row.name: -flt(amounts[row.name])
		/ (1 if row.party_account_currency == row.currency else flt(row.conversion_rate) or 1)
		for row in invoices
	}


def drop_the_credit_of_other_sales(taken: list, whole: bool = True) -> list:
	"""A journal can also spend, on this invoice, the credit note of another sale. Not `whole`: those that put the
	points and card of a return back on it stay."""
	journals = [row.voucher_no for row in taken if row.voucher_type == "Journal Entry"]
	line, note = frappe.qb.DocType("Journal Entry Account"), frappe.qb.DocType("Sales Invoice")
	own = (
		journals
		and (
			frappe.qb.from_(line)
			.join(note)
			.on((line.reference_type == "Sales Invoice") & (note.name == line.reference_name))
			.select(line.parent, note.return_against)
			.where(line.parent.isin(journals) & (note.is_return == 1))
		).run()
	)
	gifts = set()
	if journals and not whole and frappe.get_meta("Journal Entry").has_field(GIVES_BACK):
		filters = {"name": ["in", journals], GIVES_BACK: ["is", "set"]}
		gifts = set(frappe.get_all("Journal Entry", filters, pluck="name"))
	return [
		row
		for row in taken
		if row.voucher_type != "Journal Entry"
		or row.voucher_no in gifts
		or (row.voucher_no, row.against_voucher_no) in own
	]


def is_credited_whole(invoice, taken_off: float) -> bool:
	"""Nothing is left to ask, and nothing was ever paid: its own credit notes (read_taken_off) took it all."""
	total = flt(invoice.rounded_total) or flt(invoice.grand_total)
	return taken_off > 0.01 and flt(total - taken_off, 2) <= 0.01


def read_credited_whole(invoices: list) -> set[str]:
	"""the invoices brought to nothing though nobody gave money: their own credit notes took it all, what
	those gave back of the points and of the card included."""
	names = [row.name for row in invoices]
	taken, given = read_taken_off(names, own=True), read_given_back_on_notes(names)
	return {
		row.name
		for row in invoices
		if is_credited_whole(row, flt(taken.get(row.name)) + flt(given.get(row.name)))
	}


def read_given_back_on_notes(invoice_names: list[str]) -> dict[str, float]:
	"""{invoice: the points and card its credit notes gave back out of their own balance}: those of an
	invoice that asked for nothing any more, so none of it was taken off the invoice (read_taken_off)."""
	if not invoice_names or not frappe.get_meta("Journal Entry").has_field(GIVES_BACK):
		return {}
	line, journal = frappe.qb.DocType("Journal Entry Account"), frappe.qb.DocType("Journal Entry")
	note = frappe.qb.DocType("Sales Invoice")
	rows = (
		frappe.qb.from_(line)
		.join(journal)
		.on(journal.name == line.parent)
		.join(note)
		.on((line.reference_type == "Sales Invoice") & (note.name == line.reference_name))
		.select(
			note.return_against,
			note.currency,
			note.party_account_currency,
			note.conversion_rate,
			Sum(line.debit_in_account_currency).as_("amount"),
		)
		.where((journal.docstatus == 1) & (journal[GIVES_BACK] == note.name))
		.where((note.is_return == 1) & note.return_against.isin(invoice_names))
		.groupby(note.name)
	).run(as_dict=True)
	given = defaultdict(float)
	for row in rows:
		same = row.party_account_currency == row.currency
		given[row.return_against] += flt(row.amount) / (1 if same else flt(row.conversion_rate) or 1)
	return given


def read_note_journals(notes: list[str]) -> dict[str, list[set[str]]]:
	"""{credit note: for each journal that used it, the invoices it was set against}. None of them: the
	money went back another way, to a gift card."""
	if not notes:
		return {}
	line, journal = frappe.qb.DocType("Journal Entry Account"), frappe.qb.DocType("Journal Entry")
	used = (
		frappe.qb.from_(line)
		.join(journal)
		.on(journal.name == line.parent)
		.select(line.parent, line.reference_name)
		.distinct()
		.where((line.reference_type == "Sales Invoice") & line.reference_name.isin(notes))
		.where((journal.docstatus == 1) & (journal.voucher_type != "Exchange Gain Or Loss"))
	).run()
	if not used:
		return {}
	lines = {"parent": ["in", [parent for parent, _note in used]], "reference_type": "Sales Invoice"}
	named = {}
	for row in frappe.get_all("Journal Entry Account", lines, ["parent", "reference_name"]):
		named.setdefault(row.parent, set()).add(row.reference_name)
	# One journal can give several credit notes back to a card: another note is not an invoice.
	sales = {"name": ["in", list(set().union(*named.values()))], "is_return": 0}
	invoices = set(frappe.get_all("Sales Invoice", sales, pluck="name"))
	journals = {}
	for parent, note in used:
		journals.setdefault(note, []).append(named[parent] & invoices)
	return journals


def get_credited_off(order) -> float:
	return read_credited_off([order.name]).get(order.name, 0.0)


def read_credited_off(
	order_names: list[str], *, own: bool = False, whole: bool | None = None
) -> dict[str, float]:
	"""{order: what credit notes took off its invoices}: the buyer owes that much less. `own`, `whole`: read_taken_off.
	Without them, the discounts given for an early payment too."""
	names = [cstr(name) for name in order_names if name]
	if not names:
		return {}
	billed = {"sales_order": ["in", names], "docstatus": 1}
	invoices = frappe.get_all("Sales Invoice Item", billed, pluck="parent", distinct=True)
	taken = read_taken_off(invoices, own=own, whole=whole)
	# A receipt may still point at the order itself: nothing was billed when the money came.
	discounts = {} if own else early_discount.read_taken([*invoices, *names])
	for name in set(invoices) & set(discounts):
		taken[name] = taken.get(name, 0.0) + discounts.pop(name)
	if not taken:
		return discounts
	rows = frappe.get_all(
		"Sales Invoice Item",
		filters={"parent": ["in", list(taken)]},
		fields=["parent", "sales_order", "base_net_amount"],
	)
	# An invoice of several orders shares it by its lines, as read_orders_payments_batch shares its payments.
	credited = dict(discounts)
	for name, worth in taken.items():
		lines = [row for row in rows if row.parent == name]
		total = sum(abs(flt(row.base_net_amount)) for row in lines)
		for order in {row.sales_order for row in lines} & set(names):
			own = sum(abs(flt(row.base_net_amount)) for row in lines if row.sales_order == order)
			credited[order] = credited.get(order, 0.0) + worth * (own / total if total else 0)
	return less_billed_again(credited)
