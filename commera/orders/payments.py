# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

from collections import defaultdict

import frappe
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Coalesce, Max, NullIf, Sum
from frappe.utils.data import cint, cstr, flt, getdate
from pypika import Table
from pypika.terms import Criterion, ExistsCriterion, Function, Term

from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # //// Neoffice
from commera.commera_b2b.offline import (  # //// Neoffice — see describe_payment_state
	GIFT_CARD,
	LOYALTY,
	PICKUP,
)
from commera.commera_loyalty.orders import get_card_receipts, read_given_back  # //// Neoffice
from commera.commera_loyalty.returns import GIVES_BACK  # //// Neoffice
from commera.commera_payment_gateways.doctype.gateway_payment_request.gateway_payment_request import (
	read_gateway_refunds,
)
from commera.core import COD_PAYMENT_MODE
from commera.doc_events.payment_entry import is_manual_refund_gateway, read_gateway_requests
from commera.orders.packages import locking_reads, payable_total
from commera.refunds import is_cancelled  # //// Neoffice
from commera.roles import is_commera_admin

PAYMENT_REMARK_PREFIX = "Commera payment · "
REFUND_ORDER_REMARK_PREFIX = "Refund for Sales Order "


def can_record_payment(sales_order: str) -> bool:
	return bool(
		frappe.has_permission("Sales Order", doc=sales_order, ptype="write")
		and (frappe.has_permission("Payment Entry", ptype="create") or is_commera_admin())
	)


def require_payment_permission(sales_order: str):
	if not can_record_payment(sales_order):
		frappe.throw(
			_("You do not have permission to record payments for this order."), frappe.PermissionError
		)


def payment_read_scope():
	if frappe.has_permission("Payment Entry", ptype="read"):
		return frappe.qb.get_query("Payment Entry", fields=["name"], ignore_permissions=False)
	payment = frappe.qb.DocType("Payment Entry")
	return frappe.qb.from_(payment).select(payment.name).where(payment.name.isnull())


def read_orders_payments_batch(
	order_names: list[str],
	orders: dict | list | None = None,
	*,
	for_update: bool = False,
	permitted_payments=None,
	invoices_out: dict[str, list[str]] | None = None,
) -> dict[str, frappe._dict]:
	"""Batch allocated receipts attributable to each order in a constant number of queries.
	`for_update` locks the invoice and payment rows; wrap it in latest_committed_reads."""
	names = [cstr(name) for name in order_names if name]
	if not names:
		return {}

	orders_by_name = {}
	if orders:
		rows = orders.values() if isinstance(orders, dict) else orders
		candidate = {cstr(row.name): row for row in rows if row.get("name")}
		if all(
			name in candidate
			and candidate[name].get("currency") is not None
			and candidate[name].get("conversion_rate") is not None
			for name in names
		):
			orders_by_name = {name: candidate[name] for name in names}
	if not orders_by_name:
		orders_by_name = {
			cstr(row.name): row
			for row in frappe.get_all(
				"Sales Order",
				filters={"name": ["in", names]},
				fields=["name", "currency", "conversion_rate"],
			)
		}
	if not orders_by_name:
		return {}

	found_names = list(orders_by_name)
	sii_match = frappe.qb.DocType("Sales Invoice Item").as_("sii_match")
	si_match = frappe.qb.DocType("Sales Invoice").as_("si_match")
	matching_invoices = (
		frappe.qb.from_(sii_match)
		.join(si_match)
		.on(si_match.name == sii_match.parent)
		.select(si_match.name)
		.where(sii_match.sales_order.isin(found_names))
		.where(si_match.docstatus == 1)
		.where(si_match.is_return == 0)
	)
	if for_update:
		matching_invoices = list({row[0] for row in matching_invoices.for_update().run()})
	sii = frappe.qb.DocType("Sales Invoice Item")
	si = frappe.qb.DocType("Sales Invoice")
	inv_item_query = (
		frappe.qb.from_(sii)
		.join(si)
		.on(si.name == sii.parent)
		.select(
			si.name,
			si.creation,
			si.currency,
			si.party_account_currency,
			si.conversion_rate,
			sii.sales_order,
			sii.base_net_amount,
		)
		.where(sii.parent.isin(matching_invoices))
	)
	if for_update:
		inv_item_query = inv_item_query.for_update()
	inv_item_rows = inv_item_query.run(as_dict=True) if matching_invoices else []

	invoices = {}
	invoice_totals: dict[str, float] = {}
	invoice_order_shares: dict[str, dict[str, float]] = {}
	order_invoice_dates: dict[str, dict[str, object]] = {}
	for item in inv_item_rows:
		inv_name = cstr(item.name)
		invoices.setdefault(inv_name, item)
		net = abs(flt(item.base_net_amount))
		invoice_totals[inv_name] = invoice_totals.get(inv_name, 0.0) + net
		if item.sales_order:
			so_name = cstr(item.sales_order)
			shares = invoice_order_shares.setdefault(inv_name, {})
			shares[so_name] = shares.get(so_name, 0.0) + net
			if invoices_out is not None:
				order_invoice_dates.setdefault(so_name, {})[inv_name] = item.creation
	if invoices_out is not None:
		for so_name in found_names:
			dates = order_invoice_dates.get(so_name, {})
			invoices_out[so_name] = [
				inv for inv, _ in sorted(dates.items(), key=lambda pair: pair[1], reverse=True)
			]

	per = frappe.qb.DocType("Payment Entry Reference")
	pe = frappe.qb.DocType("Payment Entry")
	so_match = (per.reference_doctype == "Sales Order") & per.reference_name.isin(found_names)
	ref_cond = (
		so_match | ((per.reference_doctype == "Sales Invoice") & per.reference_name.isin(list(invoices)))
		if invoices
		else so_match
	)
	refs_query = (
		frappe.qb.from_(per)
		.join(pe)
		.on(pe.name == per.parent)
		.select(
			pe.name.as_("entry_name"),
			pe.paid_from_account_currency,
			pe.source_exchange_rate,
			pe.base_paid_amount,
			pe.paid_amount,
			pe.mode_of_payment,
			pe.reference_no,
			pe.party_type,
			pe.party,
			pe.company,
			pe.posting_date,
			pe.creation,
			pe.remarks,
			per.reference_doctype,
			per.reference_name,
			per.allocated_amount,
		)
		.where(pe.docstatus == 1)
		.where(pe.payment_type == "Receive")
		.where(ref_cond)
	)
	if for_update:
		refs_query = refs_query.for_update()
	if permitted_payments is not None:
		refs_query = refs_query.where(pe.name.isin(permitted_payments))
	refs = refs_query.run(as_dict=True)

	entries_meta: dict[str, frappe._dict] = {}
	per_order_entries: dict[str, dict[str, list[float]]] = {}
	for ref in refs:
		entry_name = cstr(ref.entry_name)
		entries_meta.setdefault(entry_name, ref)
		allocated = flt(ref.allocated_amount)
		if ref.reference_doctype == "Sales Invoice":
			inv_name = cstr(ref.reference_name)
			invoice = invoices.get(inv_name)
			total = invoice_totals.get(inv_name, 0.0)
			if not invoice or not total:
				continue
			base_allocated = allocated * (
				flt(invoice.conversion_rate or 1)
				if invoice.party_account_currency == invoice.currency
				else 1.0
			)
			for so_name, share in invoice_order_shares.get(inv_name, {}).items():
				order_row = orders_by_name.get(so_name)
				if not order_row:
					continue
				ratio = share / total
				base_amt = base_allocated * ratio
				order_amt = (
					allocated * ratio
					if invoice.party_account_currency == order_row.currency
					else base_amt / flt(order_row.conversion_rate or 1)
				)
				bucket = per_order_entries.setdefault(so_name, {}).setdefault(entry_name, [0.0, 0.0])
				bucket[0] += order_amt
				bucket[1] += base_amt
		else:
			so_name = cstr(ref.reference_name)
			order_row = orders_by_name.get(so_name)
			if not order_row:
				continue
			base_amt = allocated * flt(ref.source_exchange_rate or 1)
			order_amt = (
				allocated
				if ref.paid_from_account_currency == order_row.currency
				else base_amt / flt(order_row.conversion_rate or 1)
			)
			bucket = per_order_entries.setdefault(so_name, {}).setdefault(entry_name, [0.0, 0.0])
			bucket[0] += order_amt
			bucket[1] += base_amt

	# //// Neoffice — a payment booked for an order stays its money once ERPNext detaches it from a cancelled
	# //// one: the list reads it as received, not as "not charged". Ported from api/admin/fulfilment.py, where
	# //// upstream (08316a32) moved this function; the user's payment scope and the row lock apply as above.
	detached = frappe.qb.DocType("Payment Entry")
	# //// Neoffice — `Table.field` is a pypika attribute, not a method: read a column named at run time with getattr.
	order_field = getattr(detached, SALES_ORDER_FIELD)
	detached_query = (
		frappe.qb.from_(detached)
		.select(
			detached.name.as_("entry_name"),
			order_field.as_(SALES_ORDER_FIELD),
			detached.unallocated_amount,
			detached.paid_from_account_currency,
			detached.source_exchange_rate,
			detached.base_paid_amount,
			detached.paid_amount,
			detached.mode_of_payment,
			detached.reference_no,
			detached.party_type,
			detached.party,
			detached.company,
			detached.posting_date,
			detached.creation,
			detached.remarks,
		)
		.where(order_field.isin(found_names))
		.where(detached.payment_type == "Receive")
		.where(detached.docstatus == 1)
	)
	if for_update:
		detached_query = detached_query.for_update()
	if permitted_payments is not None:
		detached_query = detached_query.where(detached.name.isin(permitted_payments))
	for row in detached_query.run(as_dict=True):
		so_name = cstr(row.get(SALES_ORDER_FIELD))
		order_row = orders_by_name.get(so_name)
		if (
			not order_row
			or row.entry_name in per_order_entries.get(so_name, {})
			or flt(row.unallocated_amount) <= 0
		):
			continue
		entries_meta[row.entry_name] = row
		base_amt = flt(row.unallocated_amount) * flt(row.source_exchange_rate or 1)
		order_amt = (
			flt(row.unallocated_amount)
			if row.paid_from_account_currency == order_row.currency
			else base_amt / flt(order_row.conversion_rate or 1)
		)
		per_order_entries.setdefault(so_name, {})[row.entry_name] = [order_amt, base_amt]

	# //// Neoffice — what a gift card paid is booked by journal, not by Payment Entry (commera_loyalty). Given the
	# //// shape of a Payment Entry row: the refund matching of this module reads its fields by key.
	for so_name, entry_name, amount, details in get_card_receipts(orders_by_name):
		entries_meta[entry_name] = frappe._dict(
			entry_name=entry_name,
			party_type="",
			party="",
			company="",
			paid_from_account_currency=orders_by_name[so_name].currency,
			paid_amount=amount,
			base_paid_amount=amount,
			**details,
		)
		per_order_entries.setdefault(so_name, {})[entry_name] = [amount, amount]

	result: dict[str, frappe._dict] = {}
	for so_name, entry_map in per_order_entries.items():
		order_row = orders_by_name[so_name]
		precision = frappe.get_precision("Sales Order", "grand_total", order_row.currency)
		payments = []
		received = 0.0
		base_received = 0.0
		for entry_name, (order_amt, base_amt) in entry_map.items():
			meta = entries_meta[entry_name]
			rounded_amt = flt(order_amt, precision)
			received += rounded_amt
			base_received += base_amt
			payments.append(
				{
					"id": entry_name,
					"entry": meta,
					"amount": rounded_amt,
					"base_amount": base_amt,
					"at": cstr(meta.creation or meta.posting_date),
					"reference": meta.reference_no
					if meta.reference_no and meta.reference_no != so_name
					else "",
				}
			)
		payments.sort(key=lambda row: row["at"])
		result[so_name] = frappe._dict(
			received=flt(received, precision),
			precision=precision,
			conversion_rate=flt(order_row.conversion_rate) or 1,
			currency=order_row.currency,
			base_received=flt(base_received),
			payments=payments,
		)
	return result


def read_taken_off(invoice_names: list[str], *, own: bool = False) -> dict[str, float]:
	"""//// Neoffice — {invoice: what credit notes took off it, themselves or by a journal, less the points and card they
	gave back}, in its currency. `own`: its own returns alone, whole: the credit of another sale paid for it."""
	if not invoice_names:
		return {}
	ledger = frappe.qb.DocType("Payment Ledger Entry")
	note, journal = frappe.qb.DocType("Sales Invoice").as_("note"), frappe.qb.DocType("Journal Entry")
	# //// Neoffice — the journal of commera_loyalty/returns.py puts back on the invoice what the card and points took.
	by_credit = (note.is_return == 1) | (journal.voucher_type == "Credit Note")
	if not own and frappe.get_meta("Journal Entry").has_field(GIVES_BACK):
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
		.where(by_credit)  # //// Neoffice
		.groupby(ledger.against_voucher_no, ledger.voucher_type, ledger.voucher_no)
	).run(as_dict=True)
	amounts = {}
	for row in drop_the_credit_of_other_sales(taken) if own else taken:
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


def drop_the_credit_of_other_sales(taken: list) -> list:
	"""//// Neoffice — a journal can also spend, on this invoice, the credit note of another sale."""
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
	return [
		row
		for row in taken
		if row.voucher_type != "Journal Entry" or (row.voucher_no, row.against_voucher_no) in own
	]


def is_credited_whole(invoice, taken_off: float) -> bool:
	"""//// Neoffice — nothing is left to ask, and nothing was ever paid: its own credit notes (read_taken_off) took it all."""
	total = flt(invoice.rounded_total) or flt(invoice.grand_total)
	return taken_off > 0.01 and flt(total - taken_off, 2) <= 0.01


def read_credited_whole(invoices: list) -> set[str]:
	"""//// Neoffice — the invoices brought to nothing though nobody gave money: their own credit notes took it all, what
	those gave back of the points and of the card included."""
	names = [row.name for row in invoices]
	taken, given = read_taken_off(names, own=True), read_given_back_on_notes(names)
	return {
		row.name
		for row in invoices
		if is_credited_whole(row, flt(taken.get(row.name)) + flt(given.get(row.name)))
	}


def read_given_back_on_notes(invoice_names: list[str]) -> dict[str, float]:
	"""//// Neoffice — {invoice: the points and card its credit notes gave back out of their own balance}: those of an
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
	"""//// Neoffice — {credit note: for each journal that used it, the invoices it was set against}. None of them: the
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


def read_credited_off(order_names: list[str], *, own: bool = False) -> dict[str, float]:
	"""//// Neoffice — {order: what credit notes took off its invoices}: the buyer owes that much less."""
	names = [cstr(name) for name in order_names if name]
	if not names:
		return {}
	billed = {"sales_order": ["in", names], "docstatus": 1}
	invoices = frappe.get_all("Sales Invoice Item", billed, pluck="parent", distinct=True)
	taken = read_taken_off(invoices, own=own)
	if not taken:
		return {}
	rows = frappe.get_all(
		"Sales Invoice Item",
		filters={"parent": ["in", list(taken)]},
		fields=["parent", "sales_order", "base_net_amount"],
	)
	# An invoice of several orders shares it by its lines, as read_orders_payments_batch shares its payments.
	credited = {}
	for name, worth in taken.items():
		lines = [row for row in rows if row.parent == name]
		total = sum(abs(flt(row.base_net_amount)) for row in lines)
		for order in {row.sales_order for row in lines} & set(names):
			own = sum(abs(flt(row.base_net_amount)) for row in lines if row.sales_order == order)
			credited[order] = credited.get(order, 0.0) + worth * (own / total if total else 0)
	return credited


def format_order_payments_detail(batch, fallback_method: str | None = None) -> list[dict]:
	if not batch:
		return []
	return [
		{
			"id": row["id"],
			"method": extract_payment_method(row["entry"], fallback_method),
			"amount": row["amount"],
			"at": row["at"],
			"reference": row["reference"],
		}
		for row in batch.payments
	]


def read_order_payments_detail(
	sales_order: str,
	fallback_method: str | None = None,
	*,
	for_update: bool = False,
	permitted_payments=None,
) -> list[dict]:
	"""Read only allocated receipts attributable to this order, in its currency."""
	with locking_reads(for_update):
		batch = read_orders_payments_batch(
			[sales_order], for_update=for_update, permitted_payments=permitted_payments
		).get(cstr(sales_order))
	return format_order_payments_detail(batch, fallback_method)


def extract_payment_method(entry, fallback_method: str | None = None) -> str:
	remarks = cstr(entry.remarks or "").strip()
	if remarks.startswith(PAYMENT_REMARK_PREFIX):
		return remarks[len(PAYMENT_REMARK_PREFIX) :].splitlines()[0].strip()
	mode = cstr(entry.mode_of_payment or "")
	if mode == COD_PAYMENT_MODE:
		return _("Cash on delivery")
	return mode or fallback_method or _("Payment")


def zero_due_orders_query():
	"""A submitted zero invoice settles a zero order without a Payment Entry."""
	order = frappe.qb.DocType("Sales Order")
	line = frappe.qb.DocType("Sales Invoice Item")
	invoice = frappe.qb.DocType("Sales Invoice")

	def zero_due(doc):
		return (doc.grand_total == 0) | (
			(doc.disable_rounded_total == 0) & (doc.rounded_total == 0) & (doc.rounding_adjustment != 0)
		)

	return (
		frappe.qb.from_(order)
		.join(line)
		.on(line.sales_order == order.name)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(order.name)
		.distinct()
		.where(order.docstatus == 1)
		.where(zero_due(order))
		.where(invoice.docstatus == 1)
		.where(invoice.is_return == 0)
		.where(invoice.outstanding_amount == 0)
		.where(zero_due(invoice))
	)


def read_zero_due_orders(order_names, orders):
	if orders:
		rows = orders.values() if isinstance(orders, dict) else orders
		if all(row.get("grand_total") is not None and payable_total(row) != 0 for row in rows):
			return set()
	order = frappe.qb.DocType("Sales Order")
	names = zero_due_orders_query().where(order.name.isin(order_names)).run(pluck=True)
	return {cstr(name) for name in names}


def read_paid_orders(
	order_names: list,
	orders: dict | list | None = None,
	*,
	permitted_payments=None,
	allocated_by_order: dict | None = None,
) -> dict:
	"""What each paid order on a page received and had refunded, in constant queries however long the page.
	Includes invoiced zero-balance orders, which need no receipt."""
	if not order_names:
		return {}
	if allocated_by_order is None:
		allocated_by_order = read_orders_payments_batch(
			order_names, orders=orders, permitted_payments=permitted_payments
		)
	receipts = [
		payment["entry"]
		for allocated in allocated_by_order.values()
		if allocated.received > 0
		for payment in allocated.payments
	]
	refunds = read_refund_entries(receipts, permitted_payments=permitted_payments)
	references = {receipt.reference_no for receipt in receipts if receipt.reference_no}
	requests = read_gateway_requests((), references=references) if references else ()
	gateway_refunds = read_refunds_by_request(requests)
	requests_by_ref = {request.order_ref: request for request in requests}
	paid_orders = {}
	zero_due = read_zero_due_orders(order_names, orders)
	# //// Neoffice — what a gift card paid goes back on the card, by no Payment Entry: a cancelled order would say
	# //// for ever that its refund is being processed. Who reads no payment is told of no refund.
	reads_payments = permitted_payments is None or frappe.has_permission("Payment Entry", ptype="read")
	on_cards = read_given_back(
		[
			name
			for name, allocated in allocated_by_order.items()
			if reads_payments and any(row["entry"].get("booked_by_journal") for row in allocated.payments)
		]
	)
	for order_name in order_names:
		key = cstr(order_name)
		allocated = allocated_by_order.get(key)
		if not allocated or allocated.received <= 0:
			if key in zero_due:
				paid_orders[key] = frappe._dict(
					received=0.0,
					base_received=0.0,
					refunded=0.0,
					base_refunded=0.0,
					refunded_on=None,
					refunds=[],
					zero_due=True,
				)
			continue
		totals = frappe._dict(
			received=allocated.received,
			base_received=allocated.base_received,
			refunded=0.0,
			base_refunded=0.0,
			refunded_on=None,
			refunds=[],
		)
		for group_key, payments in group_receipt_payments(allocated.payments).items():
			balance = settle_receipt_group(
				payments,
				refunds.get(group_key, ()),
				requests_by_ref.get(group_key[0]),
				gateway_refunds,
				key,
				allocated.conversion_rate,
				allocated.currency,
			)
			totals.base_refunded += balance.order_gateway_only * balance.gateway_rate
			totals.refunded += balance.gateway_refunded_in_order
			for entry, base, amount in balance.entries:
				if not entry.get("visible", True):
					continue
				date = getdate(entry.posting_date)
				totals.refunded += amount
				totals.base_refunded += base
				totals.refunded_on = max(date, totals.refunded_on or date)
				totals.refunds.append({"name": entry.name, "amount": amount, "date": date})
		if back := on_cards.get(key):  # //// Neoffice
			totals.refunded += back.amount
			totals.base_refunded += back.amount
			totals.refunded_on = max(back.date, totals.refunded_on or back.date)
			totals.refunds.append(
				{"name": back.ref, "on_gift_card": 1, "amount": back.amount, "date": back.date}
			)
		totals.refunded = flt(totals.refunded, allocated.precision)
		paid_orders[key] = totals
	# //// Neoffice — an order whose rest was credited is paid once that rest is taken off.
	for key, credited in read_credited_off(
		[key for key, totals in paid_orders.items() if totals.received]
	).items():
		paid_orders[key].credited_off = credited
	return paid_orders


def describe_payment_state(order, paid_orders: dict) -> dict:
	"""paid | cod | at_pickup | pending | not_charged | refunded | partially_refunded, the one payment wording for
	the list and the order. `paid_orders` comes from read_paid_orders."""
	totals = paid_orders.get(cstr(order.name))
	if not (totals and totals.received) and is_cancelled(order):  # //// Neoffice — by a credit note too
		return {"key": "not_charged", "label": _("Not charged")}
	if totals and totals.get("zero_due"):
		# //// Neoffice — nobody paid an order that asked for nothing, unless a gift card or points took it there.
		took_it_all = order.custom_ecommerce_payment_mode in (GIFT_CARD, LOYALTY)
		return {"key": "paid", "label": _("Paid") if took_it_all else _("No payment due")}
	if not (totals and totals.received) and order.custom_ecommerce_payment_mode == "COD":
		return {"key": "cod", "label": _("Cash on delivery")}
	# //// Neoffice — to be paid when its buyer comes for it; once it has left, the money is simply missing.
	if (
		not (totals and totals.received)
		and order.custom_ecommerce_payment_mode == PICKUP
		and flt(order.get("per_delivered")) < 100
	):
		return {"key": "at_pickup", "label": _("To collect at pickup")}
	if not (totals and totals.received):
		return {"key": "pending", "label": _("Payment pending")}
	if totals.refunded >= totals.received:
		return {"key": "refunded", "label": _("Refunded")}
	if totals.refunded > 0:
		return {"key": "partially_refunded", "label": _("Partly refunded")}
	order_total = payable_total(order) - flt(totals.get("credited_off"))  # //// Neoffice — read_credited_off
	if order_total > 0 and flt(totals.received) < order_total - 0.01:
		return {"key": "partially_paid", "label": _("Partly paid")}
	return {"key": "paid", "label": _("Paid")}


def describe_payment_method(payment_mode: str | None) -> str | None:
	"""The shopper's way of paying in the owner's words: COD is spelled out."""
	if payment_mode == "COD":
		return _("Cash on delivery")
	return _(payment_mode) if payment_mode else None


def describe_payment(order) -> dict:
	"""describe_payment_state for one order."""
	return describe_payment_state(order, read_paid_orders([order.name], orders={cstr(order.name): order}))


def get_refund_entry_original(entry, *, for_update=False):
	name, amended_from = entry.name, entry.amended_from
	while amended_from:
		name = amended_from
		amended_from = frappe.db.get_value("Payment Entry", name, "amended_from", for_update=for_update)
	return cstr(name)


def refund_receipt_key(entry):
	"""Staff may pay a refund back by another mode, so the mode is not part of the match."""
	return tuple(cstr(entry[field]) for field in ("reference_no", "party_type", "party", "company"))


def refund_receipt_match(receipt, payout):
	return (
		(receipt.reference_no == payout.reference_no)
		& (receipt.party_type == payout.party_type)
		& (receipt.party == payout.party)
		& (receipt.company == payout.company)
	)


def refund_receipt_groups(entry, receipts):
	return Criterion.any(
		(entry.reference_no == reference)
		& (entry.party_type == party_type)
		& (entry.party == party)
		& (entry.company == company)
		for reference, party_type, party, company in sorted({refund_receipt_key(row) for row in receipts})
	)


def build_receipt_group_total(receipt):
	group = frappe.qb.DocType("Payment Entry").as_("group_receipt")
	return (
		frappe.qb.from_(group)
		.select(Sum(group.base_paid_amount))
		.where(group.docstatus == 1)
		.where(group.payment_type == "Receive")
		.where(refund_receipt_match(group, receipt))
	)


def refund_order_match(order, payout):
	order_name = Function("SUBSTRING", payout.remarks, len(REFUND_ORDER_REMARK_PREFIX) + 1)
	return (
		payout.remarks.like(f"{REFUND_ORDER_REMARK_PREFIX}%")
		& (order.name == order_name)
		& (order.customer == payout.party)
		& (order.company == payout.company)
	)


def refund_allocation(amount, allocation, group_total, *, owner, matches_owner, owner_cash=1, owner_total=1):
	"""Use the full capture group for unmarked payouts and the named order's captures for marked payouts."""
	if isinstance(amount, Term):
		return (
			Case()
			.when(owner.isnull(), Coalesce(amount * allocation / NullIf(group_total, 0), 0))
			.when(matches_owner, Coalesce(amount * owner_cash / NullIf(owner_total, 0), 0))
			.else_(0)
		)
	if owner:
		return amount * owner_cash / owner_total if matches_owner and owner_total else 0
	return amount * allocation / group_total if group_total else 0


def gateway_only_refund(settled, mirrored):
	difference = settled - mirrored
	return Function("GREATEST", difference, 0) if isinstance(difference, Term) else max(difference, 0)


def gateway_base_rate(currency_code, order_rate, receipt_currency, receipt_rate):
	if isinstance(receipt_rate, Term):
		return (
			Case()
			.when(
				NullIf(currency_code, "").notnull() & (currency_code != receipt_currency),
				Coalesce(NullIf(order_rate, 0), NullIf(receipt_rate, 0), 1),
			)
			.else_(Coalesce(NullIf(receipt_rate, 0), 1))
		)
	if currency_code and currency_code != receipt_currency and order_rate:
		return flt(order_rate)
	return flt(receipt_rate) or 1


def attach_refund_order(query, payout):
	order = frappe.qb.DocType("Sales Order").as_("refund_order")
	return query.left_join(order).on(refund_order_match(order, payout))


class OriginalPaymentEntry(Term):
	"""Resolve the root of an amendment chain, including cancelled intermediate entries."""

	def __init__(self, payout):
		super().__init__()
		self.payout = payout

	def get_sql(self, **kwargs):
		payment = frappe.qb.DocType("Payment Entry").as_("refund_ancestor")
		chain = Table("refund_amendments")
		request = frappe.qb.DocType("Gateway Payment Request").as_("refund_candidate_request")
		candidates = (
			frappe.qb.from_(request)
			.select(request.name)
			.where(request.order_ref == payment.reference_no)
			.where(request.ref_doctype == "Sales Order")
		)
		seed = (
			frappe.qb.from_(payment)
			.select(payment.name.as_("payout"), payment.amended_from.as_("name"))
			.where(payment.docstatus == 1)
			.where(payment.payment_type == "Pay")
			.where(payment.amended_from > "")
			.where(ExistsCriterion(candidates))
		)
		parents = (
			frappe.qb.from_(chain)
			.join(payment)
			.on(chain.name == payment.name)
			.select(chain.payout, payment.amended_from)
			.where(payment.amended_from > "")
		)
		root = (
			frappe.qb.with_(seed.union_all(parents), chain.get_table_name())
			.from_(chain)
			.select(chain.name)
			.join(payment)
			.on(chain.name == payment.name)
			.where(NullIf(payment.amended_from, "").isnull())
		)
		# Visit parents by primary key, starting from the small set produced by each iteration.
		query = root.get_sql().replace("WITH ", "WITH RECURSIVE ", 1)
		query = query.replace("FROM `refund_amendments` JOIN ", "FROM `refund_amendments` STRAIGHT_JOIN ")
		payout = self.payout.name.get_sql(**{**kwargs, "with_namespace": True})
		amended_from = self.payout.amended_from.get_sql(**{**kwargs, "with_namespace": True})
		return f"IF(NULLIF({amended_from},'') IS NULL,{payout},COALESCE(({query} AND `payout`={payout}),{payout}))"


def legacy_has_payout(request, original):
	return NullIf(request.refund_payment_entries, "").notnull() & (
		Function(
			"FIND_IN_SET",
			Function("BINARY", original),
			Function("BINARY", request.refund_payment_entries),
		)
		> 0
	)


def is_settled_refund(refund):
	"""A processed or legacy link takes precedence over pending and failed links."""
	gateway_refund = frappe.qb.DocType("Gateway Refund")
	request = frappe.qb.DocType("Gateway Payment Request")
	profile = frappe.qb.DocType("Payment Gateway Profile").as_("refund_gateway_profile")
	original = OriginalPaymentEntry(refund)
	blocked = (gateway_refund.status == "Pending") | (
		(gateway_refund.status == "Failed")
		& (
			(request.gateway == refund.mode_of_payment)
			| (profile.gateway_settings == "Mpesa Gateway Settings")
		)
	)
	state = (
		frappe.qb.from_(gateway_refund)
		.left_join(request)
		.on(request.name == gateway_refund.payment_request)
		.left_join(profile)
		.on(profile.name == request.gateway)
		.select(Max(Case().when(gateway_refund.status == "Processed", 2).when(blocked, 1).else_(0)))
		.where(gateway_refund.payment_entry == original)
	)
	legacy = (
		frappe.qb.from_(request)
		.select(request.name)
		.where(request.order_ref == refund.reference_no)
		.where(legacy_has_payout(request, original))
	)
	return (Coalesce(state, 0) != 1) | ExistsCriterion(legacy)


def is_mirrored_payout(request, profile, payout):
	row = frappe.qb.DocType("Gateway Refund").as_("gateway_payout_row")
	original = OriginalPaymentEntry(payout)
	legacy = legacy_has_payout(request, original)
	mirrored = (
		frappe.qb.from_(row)
		.select(Max(Case().when(row.status == "Processed", 1).else_(0)))
		.where(row.payment_request == request.name)
		.where(row.payment_entry == original)
	)
	manual = Case().when(profile.gateway_settings == "Mpesa Gateway Settings", 1).else_(0)
	return (Coalesce(mirrored, manual) == 1) | legacy


def read_refund_entries(receipts, *, for_update=False, permitted_payments=None):
	if not receipts:
		return {}
	payout = frappe.qb.DocType("Payment Entry")
	receipt_groups = refund_receipt_groups(payout, receipts)
	if not for_update and not (
		frappe.qb.from_(payout)
		.select(payout.name)
		.where(payout.payment_type == "Pay")
		.where(payout.docstatus == 1)
		.where(receipt_groups)
		.limit(1)
		.run()
	):
		return {}
	owner = frappe.qb.DocType("Sales Order").as_("refund_order")
	group_total = build_receipt_group_total(payout)
	if for_update:
		group_total = group_total.for_update()
	query = (
		frappe.qb.from_(payout)
		.select(
			payout.name,
			payout.reference_no,
			payout.party_type,
			payout.party,
			payout.company,
			payout.mode_of_payment,
			payout.paid_amount,
			payout.base_paid_amount,
			payout.posting_date,
			payout.amended_from,
			payout.paid_from_account_currency,
			frappe.qb.from_(owner)
			.select(owner.name)
			.where(refund_order_match(owner, payout))
			.as_("owner_order"),
			group_total.as_("group_base_paid"),
		)
		.where(payout.payment_type == "Pay")
		.where(payout.docstatus == 1)
		.where(receipt_groups)
	)
	if permitted_payments is not None:
		query = query.select(payout.name.isin(permitted_payments).as_("visible"))
	if for_update:
		query = query.for_update()
	else:
		request = frappe.qb.DocType("Gateway Payment Request")
		profile = frappe.qb.DocType("Payment Gateway Profile")
		query = (
			query.left_join(request)
			.on((request.order_ref == payout.reference_no) & (request.ref_doctype == "Sales Order"))
			.left_join(profile)
			.on(profile.name == request.gateway)
			.select(
				Coalesce(OriginalPaymentEntry(payout), payout.name).as_("original_entry"),
				Case().when(is_settled_refund(payout), 1).else_(0).as_("settled"),
				Case().when(is_mirrored_payout(request, profile, payout), 1).else_(0).as_("mirrored"),
			)
		)
	refunds = {}
	for refund in query.run(as_dict=True):
		refund.original = (
			get_refund_entry_original(refund, for_update=True) if for_update else refund.original_entry
		)
		refunds.setdefault(refund_receipt_key(refund), []).append(refund)
	return refunds


def gateway_receipt_match(request, receipt, order_name):
	return (
		(request.ref_docname == order_name)
		& (request.order_ref == receipt.reference_no)
		& (request.gateway == receipt.mode_of_payment)
	)


def read_refunds_by_request(requests, *, for_update=False):
	grouped = {}
	for row in read_gateway_refunds([request.name for request in requests], for_update=for_update):
		grouped.setdefault(row.payment_request, []).append(row)
	return grouped


def group_receipt_payments(payments):
	groups = {}
	for payment in payments:
		groups.setdefault(refund_receipt_key(payment["entry"]), []).append(payment)
	return groups


def convert_amount(amount, currency, rate, target_currency, target_rate):
	return amount if currency == target_currency else amount * rate / target_rate


def payment_amount_in(payment, currency, rate):
	if payment.paid_from_account_currency == currency:
		return flt(payment.paid_amount)
	return flt(payment.base_paid_amount) / rate


def settle_receipt_group(
	group, payouts, request, gateway_refunds, order_name, conversion_rate, currency, *, captures=None
):
	if captures is None:
		captures = [row["entry"] for row in group]

	gateway_only = reserved = 0.0
	gateway_limit = None
	gateway_currency, gateway_rate = currency, 1.0
	owner = gateway = None
	if request:
		owner, gateway = cstr(request.ref_docname), request.gateway
		rows = gateway_refunds.get(request.name, ())
		legacy = set(cstr(request.refund_payment_entries).split(",")) - {""}
		processed_amounts = defaultdict(float)
		for row in rows:
			if row.payment_entry and row.status == "Processed":
				processed_amounts[row.payment_entry] += flt(row.amount)
		processed = processed_amounts.keys() | legacy
		linked = {row.payment_entry for row in rows if row.payment_entry} | legacy
		pending = {row.payment_entry for row in rows if row.status == "Pending"}
		manual = is_manual_refund_gateway(gateway) if any("settled" not in p for p in payouts) else False
		entries = [
			p
			for p in payouts
			if p.get(
				"settled",
				p.original in processed
				or (
					p.original not in pending
					and (p.original not in linked or (not manual and p.mode_of_payment != gateway))
				),
			)
		]
		mirrored = {
			p.name
			for p in entries
			if p.get("mirrored", p.original in processed or (manual and p.original not in linked))
		}
		if receipt := next((row for row in captures if row.mode_of_payment == gateway), None):
			rate = gateway_base_rate(
				request.currency_code,
				request.order_conversion_rate,
				receipt.paid_from_account_currency,
				receipt.source_exchange_rate,
			)
			gateway_currency = request.currency_code or receipt.paid_from_account_currency
			gateway_rate = rate
			booked = sum(
				processed_amounts[p.original]
				if p.original in processed_amounts
				else payment_amount_in(p, gateway_currency, gateway_rate)
				for p in entries
				if p.name in mirrored
			)
			gateway_only = gateway_only_refund(flt(request.refund_amount), booked)
			reserved = sum(flt(row.amount) for row in rows if row.status == "Pending")
			gateway_limit = flt(request.amount) - max(flt(request.refund_amount), booked) - reserved
	else:
		entries = [p for p in payouts if p.get("settled", True)]

	allocated = sum(row["base_amount"] for row in group)
	order_entries = []
	for payout in entries:
		base = refund_allocation(
			flt(payout.base_paid_amount),
			allocated,
			flt(payout.group_base_paid),
			owner=payout.owner_order,
			matches_owner=cstr(payout.owner_order) == order_name,
		)
		if base:
			order_amount = base / conversion_rate
			if payout.paid_from_account_currency == currency:
				order_amount = flt(payout.paid_amount) * base / flt(payout.base_paid_amount)
			order_entries.append((payout, base, order_amount))

	return frappe._dict(
		payouts=entries,
		mirrored=mirrored if request else set(),
		reserved=reserved,
		gateway=gateway,
		gateway_currency=gateway_currency,
		gateway_rate=gateway_rate,
		gateway_limit=gateway_limit,
		entries=order_entries,
		gateway_only=gateway_only,
		order_gateway_only=gateway_only if owner == order_name else 0,
		order_reserved=reserved if owner == order_name else 0,
		gateway_refunded_in_order=convert_amount(
			gateway_only if owner == order_name else 0,
			gateway_currency,
			gateway_rate,
			currency,
			conversion_rate,
		),
	)
