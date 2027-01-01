# //// Neoffice — added file (no upstream equivalent)
"""The money a cancel takes out of its order's reach: ERPNext frees the order's part of a payment that paid several, and
neither its page nor Refund finds that part again. The cancel writes it as given back, once, and the shop is told to send it."""

import frappe
from frappe import _
from frappe.utils.data import flt

from commera import refunds
from commera.commera_b2b.customizations import FREED_AMOUNT_FIELD, SALES_ORDER_FIELD
from commera.commera_payment_gateways.payment_entry import (
	read_gateway_requests,
	read_order_gateway_requests,
	refund_gateway,
)
from commera.orders import refunds as upstream
from commera.orders import till
from commera.orders.payments import (
	convert_amount,
	group_receipt_payments,
	read_orders_payments_batch,
	read_refund_entries,
	read_refunds_by_request,
	refund_receipt_key,
	settle_receipt_group,
)
from commera.platform.db import latest_committed_reads


def read_parts(order_id: str, waiting: tuple | None = None) -> list:
	"""Before the cancel, the order's part of each payment that is not its own: `held` in all (`worth` in the payment's currency),
	`left` once what already went back is taken off. `waiting`: the payment a provider is giving back, and how much."""
	with latest_committed_reads():
		order = frappe.get_doc("Sales Order", order_id)
		payments = read_payments(order)
		names = [row["id"] for row in payments]
		own = {"name": ["in", names or [""]], SALES_ORDER_FIELD: order_id}
		own = set(frappe.get_all("Payment Entry", own, pluck="name"))
		return [] if own.issuperset(names) else count_parts(order, payments, own, waiting)


def read_payments(order) -> list:
	"""As its page counts them. A gift card takes its own part back."""
	allocation = read_orders_payments_batch([order.name], orders=[order]).get(order.name)
	payments = upstream.refund_payments(order, allocation, read_order_gateway_requests(order.name))
	return [row for row in payments if not row["entry"].get("booked_by_journal")]


def count_parts(order, payments: list, own: set, waiting: tuple | None) -> list:
	from commera.orders.sent_refunds import read_uncounted

	entries = [row["entry"] for row in payments]
	received, payouts = upstream.read_matching_receipts(entries), read_refund_entries(entries)
	references = {key[0] for key in received if key[0]}
	requests = read_gateway_requests((), references=references) if references else ()
	asked = {row.order_ref: row for row in requests}
	at_providers = read_refunds_by_request(requests)
	uncounted = read_uncounted(order.name)
	rate = flt(order.conversion_rate) or 1
	parts, whole = [], 0.0
	for key, group in group_receipt_payments(payments).items():
		captures = received.get(key) or [row["entry"] for row in group]
		request = asked.get(key[0])
		balance = settle_receipt_group(
			group,
			payouts.get(key, ()),
			request,
			at_providers,
			order.name,
			rate,
			order.currency,
			captures=captures,
		)
		reserved = (balance.order_reserved, balance.gateway_currency, balance.gateway_rate)
		by_provider = balance.gateway_refunded_in_order + convert_amount(*reserved, order.currency, rate)
		# What the balance counts for the order the request names, though it was asked for this one.
		sent = sum(row.amount / row.rate for row in uncounted if key[0] and row.paid_with == key[0])
		if waiting and refund_receipt_key(waiting[0].as_dict()) == key:
			sent += 0 if request and request.ref_docname == order.name else waiting[1]
		limits = [
			upstream.receipt_refund_limit(row["entry"], captures, balance, order.currency, rate)
			for row in group
		]
		left = sum(row["amount"] for row in group) - sum(row[2] for row in balance.entries)
		left -= by_provider + sent / limits[0][1]
		whole += left
		for row, (limit, _conversion) in zip(group, limits, strict=True):
			if row["id"] in own:
				continue
			receipt = row["entry"]
			same_mode = [part for part in parts if (part.key, part.mode) == (key, receipt.mode_of_payment)]
			part = frappe._dict(receipt=receipt.entry_name, key=key, mode=receipt.mode_of_payment)
			part.held = row["amount"]
			part.worth = row["base_amount"] / (flt(receipt.source_exchange_rate) or 1)
			part.left = max(min(part.held, left, limit - sum(other.left for other in same_mode)), 0)
			part.is_mixed = not key[0] or any(other["id"] in own for other in group)
			left -= part.left
			parts.append(part)
	# The accountant's own payments out bear another reference than the payment they give back.
	counted = {entry["name"] for rows in payouts.values() for entry in rows}
	whole -= sum(refunds.get_desk_refunds(order, entries, counted).values())
	for part in parts:
		part.left = max(min(part.left, whole), 0)
		whole -= part.left
	return [part for part in parts if part.held > refunds.CENT]


def is_owed(parts: list) -> bool:
	return any(part.left > refunds.CENT for part in parts)


def require_writable(order_id: str, parts: list, refuse) -> None:
	"""Before any provider is asked: what would stop the payout once its money has left."""
	order = frappe.db.get_value(
		"Sales Order", order_id, ["company", "currency", "custom_is_store_pickup"], as_dict=True
	)
	for part in parts:
		if part.left <= refunds.CENT:
			continue
		receipt = get_receipt(part)
		if receipt.paid_from_account_currency != receipt.paid_to_account_currency:
			message = _(
				"Payment {0} is in two currencies: this order's part of it cannot be given back here. In ERPNext, take the"
				" order off this payment and pay the customer, then cancel again."
			)
			refuse(message.format(receipt.name))
		till.give_back(order, receipt, receipt.mode_of_payment)


def get_receipt(part):
	"""As the payout copies it: its reference and its mode of payment say which money goes back, and by whom."""
	receipt = frappe.get_doc("Payment Entry", part.receipt)
	if refund_gateway(receipt):
		# By hand: under the provider's name, the entry would ask it for the money, once the order is cancelled.
		receipt.mode_of_payment = None
	if part.is_mixed:
		# The order's own money bears the same reference, and stays its own.
		receipt.reference_no = receipt.name
	return receipt


def write_parts(order_id: str, parts: list) -> float:
	"""Once the order is cancelled. Returns what is written though nobody has sent it, in the order's currency."""
	reached = read_what_it_reaches(order_id) if parts else ()
	written = 0.0
	for part in parts:
		if part.left > refunds.CENT and part.receipt not in reached:
			receipt = get_receipt(part)
			amount = flt(part.worth * part.left / part.held, receipt.precision("paid_amount"))
			# nobody has sent it yet: the buyer's e-mail is the cancel's, not « your refund »
			upstream.submit_refund_payment_entry(order_id, receipt, amount, cancelling=True)
			written += part.left
	return flt(written, 2)


def read_what_it_reaches(order_id: str) -> dict:
	"""{payment: its entry}, of those the order still finds."""
	return {row["id"]: row["entry"] for row in read_payments(frappe.get_doc("Sales Order", order_id))}


def note_what_was_freed(order_id: str, parts: list, waiting: tuple | None = None) -> None:
	"""The cancelled order received this money too, and its payments no longer show it: without a note, what gave it back would
	hide what the others still owe (refunds.get_what_was_freed). `waiting`: noted once it is booked (note_a_late_refund)."""
	reached = read_what_it_reaches(order_id) if parts else {}
	freed = [part for part in parts if part.receipt not in reached]
	left = sum(part.held for part in freed)
	for part in freed:
		if waiting and part.receipt == waiting[0].name:
			left -= waiting[1] * part.held / part.worth
	if left <= refunds.CENT:
		return
	order = frappe.get_doc("Sales Order", order_id)
	counted = {entry["name"] for rows in read_refund_entries([*reached.values()]).values() for entry in rows}
	party = frappe.db.get_value(
		"Payment Entry", freed[0].receipt, ["party_type", "party", "company"], as_dict=True
	)
	given = refunds.get_desk_refunds(order, [party], counted)
	left -= sum(refunds.get_what_was_freed(name, amount) for name, amount in given.items())
	filters = {"name": ["in", [name for name in given if given[name]] or [""]], FREED_AMOUNT_FIELD: 0}
	fields = ["name", "received_amount", "reference_no"]
	rows = frappe.get_all("Payment Entry", filters, fields, order_by="creation")
	# Those that say which payment they give back come first; the last one takes what is left.
	references = {reference for part in freed for reference in (part.receipt, part.key[0])}
	rows.sort(key=lambda row: row.reference_no not in references)
	for row in rows:
		share = left if row is rows[-1] else min(left, given[row.name])
		if share > refunds.CENT:
			note_on(row.name, row.received_amount * share / given[row.name])
			left -= share


def note_a_late_refund(order_id: str, payout: str, receipt: str) -> None:
	"""A provider's refund booked once the order is cancelled: the same, when the payment is out of its reach. It may give back
	more than was freed of this payment, or what another payout shows already: the rest counts against the others."""
	is_cancelled = frappe.db.get_value("Sales Order", order_id, "docstatus") == 2
	if is_cancelled and not refunds.get_invoices(order_id) and receipt not in read_what_it_reaches(order_id):
		amount = frappe.db.get_value("Payment Entry", payout, "received_amount")
		note_on(payout, max(min(amount, read_what_to_note(order_id, receipt)), 0))


def read_what_to_note(order_id: str, receipt: str) -> float:
	"""What the cancels freed of this payment and no payout bears yet."""
	fields = ["name", "reference_no", "company", "party_type", "party", FREED_AMOUNT_FIELD]
	received = frappe.db.get_value("Payment Entry", receipt, fields, as_dict=True)
	of_the_customer = {field: received[field] for field in ("company", "party_type", "party")}
	noted = {**of_the_customer, "payment_type": "Pay", "docstatus": 1, FREED_AMOUNT_FIELD: [">", 0]}
	fields = ["reference_no", "amended_from", SALES_ORDER_FIELD, FREED_AMOUNT_FIELD]
	left = flt(received[FREED_AMOUNT_FIELD])
	for row in frappe.get_all("Payment Entry", noted, fields):
		# Amended with the bank's own reference, it still gives back what the first one did.
		first = row
		while first.amended_from:
			first = frappe.db.get_value("Payment Entry", first.amended_from, fields, as_dict=True)
		row.reference_no = first.reference_no
		# One of the order's own whose reference is no payment's may give this one back too.
		if is_for(received, row) or (row[SALES_ORDER_FIELD] == order_id and not names_a_payment(row)):
			left -= row[FREED_AMOUNT_FIELD]
	return left


def is_for(receipt, payout) -> bool:
	"""It bears the payment's reference, or its name (get_receipt)."""
	return payout.reference_no in (receipt.reference_no, receipt.name)


def names_a_payment(payout) -> bool:
	either = {"reference_no": payout.reference_no, "name": payout.reference_no}
	received = {"payment_type": "Receive", "docstatus": 1}
	return bool(frappe.get_all("Payment Entry", received, or_filters=either, limit=1))


def note_on(payout: str, amount: float) -> None:
	"""In the currency of the customer's account, as on a payment received."""
	frappe.db.set_value("Payment Entry", payout, FREED_AMOUNT_FIELD, flt(amount, 9), update_modified=False)
