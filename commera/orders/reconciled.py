# //// Neoffice — added file (no upstream equivalent)
"""A payment received and a payment given back that ERPNext's Payment Reconciliation set against each other. It takes the
amount off the receipt alone (or off the credit note, by a journal entry of its own), and leaves the payment out whole and
unallocated for ever."""

from collections import defaultdict

import frappe
from frappe.query_builder.functions import Sum
from frappe.utils.data import flt

from commera.commera_b2b.customizations import SALES_ORDER_FIELD


def build_reconciled_refunds(*, by_reference: bool):
	"""{receipt: `amount`} that was reconciled with a refund: 60 received and 60 given back read, once reconciled, 0 received and
	60 given back, and hid the next payment of the order. Only a refund that is counted as given back somewhere: the receipt
	stands against it. Any other is counted nowhere, and the receipt is what it left. A refund that names an order is counted
	on it; `by_reference`, for the reader that also counts one quoting the receipt's own reference (read_refund_entries)."""
	entry, line = frappe.qb.DocType("Payment Entry"), frappe.qb.DocType("Payment Entry Reference")
	receipt, refund = entry.as_("receipt"), entry.as_("refund")
	counted = refund[SALES_ORDER_FIELD].isnotnull() & (refund[SALES_ORDER_FIELD] != "")
	if by_reference:
		counted |= refund.reference_no == receipt.reference_no
	return (
		frappe.qb.from_(line)
		.join(refund)
		.on(refund.name == line.reference_name)
		.join(receipt)
		.on(receipt.name == line.parent)
		.select(line.parent, Sum(line.allocated_amount).as_("amount"))
		.where((line.reference_doctype == "Payment Entry") & (line.docstatus == 1))
		.where((refund.payment_type == "Pay") & (refund.docstatus == 1) & counted)
		.groupby(line.parent)
	)


def put_refunds_back(receipts: list, held: dict) -> list:
	"""Rows with `entry_name` and `unallocated_amount`: see build_reconciled_refunds. `held` is {order: {receipt: …}}, what is
	still set against an order in force: of such a receipt, the rest is an excess and was never counted."""
	line = frappe.qb.DocType("Payment Entry Reference")
	names = [row.entry_name for row in receipts]
	query = build_reconciled_refunds(by_reference=True).where(line.parent.isin(names))
	reconciled = dict(query.run()) if names else {}
	for row in receipts:
		is_held = row.entry_name in held.get(row[SALES_ORDER_FIELD], {})
		free = 0 if is_held else flt(row.unallocated_amount)
		row.unallocated_amount = free + flt(reconciled.get(row.entry_name))
	return receipts


def take_off_reconciled(doctype: str, rows: list) -> list:
	"""Rows with `name` and `amount`, negative for money that went out: less what was set against it since. The receipt names it,
	or the journal entry ERPNext writes to set a credit note against it."""
	names = [row.name for row in rows if row.amount < 0]
	filters = {"reference_name": ["in", names], "docstatus": 1}
	reconciled = defaultdict(float)
	if names:
		fields = ["reference_name", "allocated_amount"]
		for line in frappe.get_all(
			"Payment Entry Reference", {**filters, "reference_doctype": doctype}, fields
		):
			reconciled[line.reference_name] += flt(line.allocated_amount)
		fields = ["reference_name", "credit_in_account_currency", "debit_in_account_currency"]
		# With a customer on the line: ERPNext names the payout in its journals of exchange gain or loss too.
		filters.update({"reference_type": doctype, "party_type": "Customer"})
		for line in frappe.get_all("Journal Entry Account", filters, fields):
			reconciled[line.reference_name] += flt(line.credit_in_account_currency)
			reconciled[line.reference_name] -= flt(line.debit_in_account_currency)
	for row in rows:
		if row.amount < 0:
			row.amount = min(row.amount + reconciled[row.name], 0)
	return rows
