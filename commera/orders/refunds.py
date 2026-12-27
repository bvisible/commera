# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from bwh_payments_core.currency import get_minor_unit_exponent
from erpnext.accounts.utils import unlink_ref_doc_from_payment_entries
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Coalesce, NullIf
from frappe.utils import cstr, flt, sha256_hash
from pypika.terms import Criterion, ExistsCriterion, Function

from commera import refunds, telemetry  # //// Neoffice — refunds: the per-order money lock
from commera.cart_charges import get_charge_amount
from commera.commera_b2b.customizations import (
	SALES_ORDER_FIELD,  # //// Neoffice — see submit_refund_payment_entry
)
from commera.commera_payment_gateways.doctype.gateway_payment_request.gateway_payment_request import (
	read_gateway_refunds,
)
from commera.commera_payment_gateways.lost_refunds import look_up_for_order  # //// Neoffice
from commera.core import COD_PAYMENT_MODE, latest_committed_reads, system_user_session
from commera.doc_events.payment_entry import (
	is_manual_refund_gateway,
	read_gateway_requests,
	read_order_gateway_requests,
	refund_gateway,
)
from commera.order_notice import tell_of_a_cancel  # //// Neoffice
from commera.orders import (
	neo_refunds,  # //// Neoffice
	till,  # //// Neoffice — see submit_refund_payment_entry
)
from commera.orders.cancellation import validate_can_cancel, validate_shoppers_order
from commera.orders.payments import (
	REFUND_ORDER_REMARK_PREFIX,
	convert_amount,
	gateway_base_rate,
	get_refund_entry_original,
	group_receipt_payments,
	payment_amount_in,
	read_orders_payments_batch,
	read_refund_entries,
	read_refunds_by_request,
	refund_receipt_groups,
	refund_receipt_key,
	settle_receipt_group,
)
from commera.orders.status import update_sales_order_ecommerce_status
from commera.plugin_events import fire_order_refunded


def cancel_shopper_order(order_id: str):
	# Before any lock: another shopper's order would wait on its rows and reveal its status.
	validate_shoppers_order(order_id)
	# //// Neoffice — one money or shipping gesture at a time on an order (commera/refunds.py): a parcel is not
	# started while this runs. Upstream takes row locks only and cancels the invoices; the file lock is kept
	# beside them so the fulfilment guard (hold_order) still sees a cancel running, and an invoice is credited.
	with refunds.order_money_lock(order_id):
		look_up_for_order(order_id)  # //// Neoffice — a refund never answered holds its amount
		written_unsent = neo_refunds.cancel_held_order(order_id)
	tell_of_a_cancel(order_id, written_unsent)  # //// Neoffice — upstream tells its own app's phones alone


def read_order_invoice_names(order_id, *, for_update=False):
	return sorted(
		set(
			frappe.db.get_values(
				"Sales Invoice Item",
				{"sales_order": order_id, "docstatus": 1},
				"parent",
				pluck=True,
				for_update=for_update,
			)
		)
	)


# //// Neoffice — nothing here calls these two: an invoiced order is credited, never cancelled (cancel_held_order).
# They stay as upstream wrote them, because upstream's module contract names cancel_order_invoices
# (test_orders_refunds_and_sdk_seam) and a later merge then touches nothing of ours.
def cancel_sales_invoice(invoice_name: str):
	sales_invoice = frappe.get_doc("Sales Invoice", invoice_name, for_update=True)
	unlink_ref_doc_from_payment_entries(sales_invoice)
	sales_invoice.flags.ignore_permissions = True
	sales_invoice.cancel()


def cancel_order_invoices(invoice_names):
	with latest_committed_reads(), system_user_session():
		for invoice_name in invoice_names:
			cancel_sales_invoice(invoice_name)


def resolve_refund_amount(
	refundable_amount: float, amount: float | None, currency: str | None = None
) -> float:
	"""Clamp a requested refund to what the order still owes back. Only `None` means "the balance":
	a non-numeric post coerces to 0, and `or` would read that as unspecified and pay out the max."""
	precision = frappe.get_precision("Sales Order", "grand_total", currency)
	refundable_amount = flt(refundable_amount, precision)
	refund_amount = refundable_amount if amount is None else flt(amount, precision)

	if refund_amount <= 0 or refund_amount > refundable_amount:
		frappe.throw(_("Refund amount must be between 0 and {0}.").format(refundable_amount))

	return refund_amount


# //// Neoffice — `credit_note`: the one this money pays first, when the merchant refunds one return (desk_returns.py).
def make_refund_payment_entry(
	order_id: str,
	amount: float | None = None,
	*,
	expected_version: str | None = None,
	credit_note: str | None = None,
	at_the_counter: dict | None = None,  # //// Neoffice — the till's session it leaves (orders/till.py)
) -> str:
	"""Submit the Payment Entry that reverses a paid order. Callers must authorize access first."""
	# //// Neoffice — the lock a cancel and a shipment take too, held until the books are committed.
	with refunds.order_money_lock(order_id):
		look_up_for_order(order_id)  # //// Neoffice — a refund never answered holds its amount
		return neo_refunds.build_refund_payment_entry(
			order_id,
			amount,
			expected_version=expected_version,
			credit_note=credit_note,
			at_the_counter=at_the_counter,  # //// Neoffice
		)


def get_refund_plan(
	order_id: str,
	amount: float | None = None,
	*,
	gateway_requests,
	cancelling: bool = False,
	expected_version: str | None = None,
) -> tuple | None:
	"""Plan a reversal while holding the gateway request and Sales Order locks."""
	with latest_committed_reads():
		refund_status = get_refund_status(order_id, for_update=True, gateway_requests=gateway_requests)
		if expected_version is not None and expected_version != refund_status.get("version"):
			frappe.throw(_("This refund has changed. Review the latest balance and try again."))
		if cancelling:
			if refund_status["pending"]:
				frappe.throw(_("A refund is pending for this order. Try cancelling again when it settles."))
			if refund_status["fully_refunded"]:
				return None
			if not refund_status["can_refund"] and is_nothing_due(order_id):
				return None
			# //// Neoffice — upstream refuses a cancel that cannot give ALL the money back online. Here the provider gives
			# back what it can and the rest stays the order's money (a transfer, cash, a shared invoice's other share), for
			# the merchant to give back once it is sent (keeps_its_money): the cancel goes on with what is refundable.
		if not refund_status["can_refund"]:
			frappe.throw(
				_("This order cannot be refunded. {0}").format(refund_status["reason"])
				if refund_status["reason"] != _("This order cannot be refunded.")
				else refund_status["reason"]
			)

		refund_amount = resolve_refund_amount(
			refund_status["refundable_amount"], amount, refund_status["currency"]
		)

		payment_entry_doc = frappe.get_doc("Payment Entry", refund_status["receipt"], for_update=True)

	if cancelling and is_manual_refund_gateway(payment_entry_doc.mode_of_payment):
		frappe.throw(_("Contact the store to cancel this order and arrange a manual refund."))

	# ponytail: single-currency refunds only, revisit when a gateway settles in another currency.
	# The reversal swaps the accounts, so equal currencies are what makes received == paid below.
	if payment_entry_doc.paid_from_account_currency != payment_entry_doc.paid_to_account_currency:
		frappe.throw(_("This payment crossed currencies; refund it from the accounts desk instead."))

	return payment_entry_doc, refund_amount * refund_status["receipt_conversion"]


def cancel_payment_entry(entry_name: str):
	frappe.get_doc("Payment Entry", entry_name, for_update=True).cancel()


@latest_committed_reads()
def cancel_failed_refund_entries(capture, gateway_requests):
	"""The gateway engine commits a payout's Pay entry before calling the gateway, so a failed payout
	leaves it submitted. Cancel it before a retry books the same money a second time."""
	requests = [
		row.name
		for row in gateway_requests
		if row.order_ref == capture.reference_no and row.gateway == capture.mode_of_payment
	]
	if not requests:
		return
	entries = frappe.db.get_values(
		"Payment Entry",
		# A payout re-recorded under another mode was paid outside the gateway; keep it.
		{
			"payment_type": "Pay",
			"docstatus": 1,
			"reference_no": capture.reference_no,
			"mode_of_payment": capture.mode_of_payment,
			"party_type": capture.party_type,
			"party": capture.party,
			"company": capture.company,
		},
		["name", "amended_from"],
		as_dict=True,
		for_update=True,
	)
	# Gateway Refund rows hold the original entry name, which an amendment does not carry.
	by_original = {get_refund_entry_original(entry, for_update=True): entry.name for entry in entries}
	statuses = {}
	if not by_original:
		return
	for row in read_gateway_refunds(requests, for_update=True):
		if row.payment_entry in by_original:
			statuses.setdefault(row.payment_entry, set()).add(row.status)
	for original in sorted(name for name, found in statuses.items() if found == {"Failed"}):
		cancel_payment_entry(by_original[original])


# //// Neoffice — the refund as ERPNext books it: against the order's credit notes when it was invoiced. The extras
# are keywords, so that a caller's three first arguments stay upstream's.
def submit_refund_payment_entry(
	order_id: str,
	payment_entry_doc,
	refund_amount: float,
	# //// Neoffice — keyword-only: whether the provider already paid, whether it is a full refund, the locked requests.
	*,
	provider_refund=None,
	full: bool = False,
	# //// Neoffice — the locked gateway requests: a failed payout is cancelled before this one is booked.
	gateway_requests=(),
	# //// Neoffice — the credit note paid first
	credit_note: str | None = None,
	at_the_counter: dict | None = None,  # //// Neoffice — see make_refund_payment_entry
) -> str | None:
	# //// Neoffice — nothing is booked while the provider has not confirmed: the merchant books it then.
	if provider_refund and provider_refund.status != "Processed":
		frappe.msgprint(refunds.not_confirmed_yet())
		return None

	# //// Neoffice — money given back by hand at the counter leaves an open drawer, asked in the name of who gives it (orders/till.py).
	counted = {}
	if not provider_refund:
		order = frappe.db.get_value(
			"Sales Order", order_id, ["company", "currency", "custom_is_store_pickup"], as_dict=True
		)
		counted = till.give_back(
			order, payment_entry_doc, payment_entry_doc.mode_of_payment, **(at_the_counter or {})
		)

	with system_user_session():
		cancel_failed_refund_entries(payment_entry_doc, gateway_requests)
		# //// Neoffice — an invoiced order's money goes back against its credit notes, never on its own.
		if refunds.get_invoices(order_id):
			if full:
				refunds.credit_the_rest(order_id)
			# //// Neoffice — the note of the return being refunded is paid first.
			new_payment_entry = refunds.pay_credit_notes(
				order_id, payment_entry_doc, refund_amount, credit_note
			)
			# //// Neoffice — money that cannot go back against a credit note says what the merchant must do first.
			if not new_payment_entry:
				refunds.throw_credit_note_needed(order_id)
			# //// Neoffice — ERPNext words an entry itself unless told not to: this wording is how a payout finds its order.
			# ERPNext words an entry itself unless told not to: this wording is how a payout finds its order.
			new_payment_entry.custom_remarks = 1
			new_payment_entry.remarks = f"{REFUND_ORDER_REMARK_PREFIX}{order_id}"
		else:
			# No invoice: the money was an advance on the order, and goes back as one.
			new_payment_entry = frappe.get_doc(
				{
					"doctype": "Payment Entry",
					"payment_type": "Pay",
					"mode_of_payment": payment_entry_doc.mode_of_payment,
					"party_type": payment_entry_doc.party_type,
					"party": payment_entry_doc.party,
					"company": payment_entry_doc.company,
					"paid_from": payment_entry_doc.paid_to,
					"paid_to": payment_entry_doc.paid_from,
					"paid_amount": refund_amount,
					# validate_mandatory() runs before set_amounts(), so set_received_amount() never gets
					# to derive this and the entry cannot insert. Equal currencies make the two the same.
					"received_amount": refund_amount,
					"reference_no": payment_entry_doc.reference_no,
					"reference_date": frappe.utils.nowdate(),
					# //// Neoffice — the same wording on an advance's payout, so the order finds it too.
					"custom_remarks": 1,
					"remarks": f"{REFUND_ORDER_REMARK_PREFIX}{order_id}",
				}
			)
		new_payment_entry.set(SALES_ORDER_FIELD, order_id)  # //// Neoffice — which order it was for
		new_payment_entry.update(counted)  # //// Neoffice — see above
		new_payment_entry.insert(ignore_permissions=True)
		# //// Neoffice — the provider already gave the money back: the entry's own hook must not ask again.
		if provider_refund:
			provider_refund.db_set("payment_entry", new_payment_entry.name)
		new_payment_entry.submit()

	# Fired here too: cancel_order unlinks the capture first, so the Payment Entry hook can't find the order.
	order = frappe.db.get_value(
		"Sales Order", order_id, ["name", "currency", "conversion_rate"], as_dict=True
	)
	order.refunded_amount = new_payment_entry.received_amount
	fire_order_refunded(new_payment_entry, [order])
	telemetry.capture("refund_issued")
	return new_payment_entry.name


def get_order_payments(
	order_id: str | int, *, for_update: bool = False, gateway_requests=None, order=None
) -> list:
	"""Submitted captures for one order, oldest first: those booked against its invoice or the order itself,
	and its gateway captures, which a cancelled invoice no longer references."""
	invoice_names = read_order_invoice_names(order_id, for_update=for_update)

	reference_filters = [{"reference_doctype": "Sales Order", "reference_name": order_id}]
	if invoice_names:
		reference_filters.append(
			{"reference_doctype": "Sales Invoice", "reference_name": ["in", invoice_names]}
		)

	payment_entry_names = set()
	for filters in reference_filters:
		payment_entry_names.update(
			frappe.db.get_values(
				"Payment Entry Reference", filters, "parent", pluck=True, for_update=for_update
			)
		)
	# //// Neoffice — a payment booked for the order stays its money once ERPNext detaches it (a cancelled order, an
	# amended invoice): without it the cancelled order's refund would find no payment, and the locks of a refund no
	# receipt to take.
	payment_entry_names.update(
		frappe.db.get_values(
			"Payment Entry",
			{SALES_ORDER_FIELD: order_id, "payment_type": "Receive", "docstatus": 1},
			"name",
			pluck=True,
			for_update=for_update,
		)
	)
	return read_gateway_captures(
		order_id, payment_entry_names, for_update=for_update, gateway_requests=gateway_requests, order=order
	)


def read_gateway_captures(
	order_id, payment_entry_names, *, for_update=False, gateway_requests=None, order=None
):
	if gateway_requests is None:
		gateway_requests = read_order_gateway_requests(order_id, for_update=for_update)
	recorded = {row.capture_payment_entry: row for row in gateway_requests if row.capture_payment_entry}
	payments = read_capture_entries(payment_entry_names | recorded.keys(), for_update=for_update)
	submitted = {entry.name: entry for entry in payments if entry.docstatus == 1}
	for entry in payments:
		if entry.docstatus == 2 and (request := recorded.get(entry.name)):
			if replacement := read_capture_amendment(entry, request, for_update=for_update):
				submitted[replacement.name] = replacement

	matched = {(entry.reference_no, entry.mode_of_payment) for entry in submitted.values()}
	legacy_requests = [
		row
		for row in gateway_requests
		if row.order_ref and not row.capture_payment_entry and (row.order_ref, row.gateway) not in matched
	]
	if legacy_requests:
		order = order or frappe.db.get_value(
			"Sales Order", order_id, ["name", "customer", "company", "docstatus"], as_dict=True
		)
		if order and order.docstatus == 2:
			for entry in read_legacy_gateway_captures(order, legacy_requests, for_update=for_update):
				submitted[entry.name] = entry

	return sorted(submitted.values(), key=lambda entry: (entry.creation, entry.name))


CAPTURE_FIELDS = [
	"name",
	"creation",
	"docstatus",
	"paid_amount",
	"base_paid_amount",
	"paid_from_account_currency",
	"source_exchange_rate",
	"reference_no",
	"mode_of_payment",
	"party_type",
	"party",
	"company",
	"paid_from",
	"paid_to",
]


def read_capture_entries(names, *, for_update=False):
	if not names:
		return []
	return frappe.db.get_values(
		"Payment Entry",
		{"name": ["in", sorted(names)], "payment_type": "Receive", "docstatus": ["in", [1, 2]]},
		CAPTURE_FIELDS,
		as_dict=True,
		order_by="name",
		for_update=for_update,
	)


def read_capture_amendment(original, request, *, for_update=False):
	frontier = [original.name]
	submitted = []
	while frontier:
		children = frappe.db.get_values(
			"Payment Entry",
			{"amended_from": ["in", frontier], "docstatus": ["in", [1, 2]]},
			[*CAPTURE_FIELDS, "payment_type"],
			as_dict=True,
			for_update=for_update,
		)
		frontier = [child.name for child in children if child.docstatus == 2]
		submitted.extend(child for child in children if child.docstatus == 1)

	if len(submitted) != 1:
		return None
	replacement = submitted[0]
	receipt_rate = flt(original.source_exchange_rate) or 1
	request_rate = gateway_base_rate(
		request.currency_code,
		request.order_conversion_rate,
		original.paid_from_account_currency,
		receipt_rate,
	)
	request_remaining = convert_amount(
		flt(request.amount) - flt(request.refund_amount),
		request.currency_code or original.paid_from_account_currency,
		request_rate,
		original.paid_from_account_currency,
		receipt_rate,
	)
	required = min(flt(original.paid_amount), request_remaining)
	if (
		replacement.payment_type == "Receive"
		and refund_receipt_key(replacement) == refund_receipt_key(original)
		and replacement.reference_no == request.order_ref
		and replacement.mode_of_payment == request.gateway
		and (replacement.paid_from, replacement.paid_to) == (original.paid_from, original.paid_to)
		and flt(replacement.paid_amount) >= required
	):
		return replacement
	return None


def verified_refund_amount(payout, request):
	if not request.currency_code or not request.order_conversion_rate:
		return payout.paid_amount
	converted = payout.paid_amount * Coalesce(NullIf(payout.source_exchange_rate, 0), 1)
	return (
		Case()
		.when(
			NullIf(payout.paid_from_account_currency, "").notnull()
			& (payout.paid_from_account_currency != request.currency_code),
			Function(
				"ROUND",
				converted / request.order_conversion_rate,
				get_minor_unit_exponent(request.currency_code),
			),
		)
		.else_(payout.paid_amount)
	)


def read_legacy_gateway_captures(order, requests, *, for_update=False):
	entry = frappe.qb.DocType("Payment Entry")
	payout = frappe.qb.DocType("Payment Entry").as_("payout")
	refund = frappe.qb.DocType("Gateway Refund")
	reference = frappe.qb.DocType("Payment Entry Reference")
	references = frappe.qb.from_(reference).select(reference.name).where(reference.parent == entry.name)
	sessions = Criterion.any(
		(refund.payment_request == request.name)
		& (payout.reference_no == request.order_ref)
		& (payout.mode_of_payment == request.gateway)
		& (refund.amount == verified_refund_amount(payout, request))
		for request in requests
	)
	# Historical payouts store the Pay entry, whose reversal fields identify the original receipt.
	matches = (
		frappe.qb.from_(refund)
		.join(payout)
		.on(payout.name == refund.payment_entry)
		.join(entry)
		.on(
			(entry.reference_no == payout.reference_no)
			& (entry.mode_of_payment == payout.mode_of_payment)
			& (entry.party_type == payout.party_type)
			& (entry.party == payout.party)
			& (entry.company == payout.company)
			& (entry.paid_from == payout.paid_to)
			& (entry.paid_to == payout.paid_from)
		)
		.select(
			refund.payment_request,
			entry.name,
			entry.docstatus,
			Case().when(ExistsCriterion(references), 1).else_(0).as_("allocated"),
		)
		.where(
			sessions
			& (refund.status == "Failed")
			& (payout.payment_type == "Pay")
			& payout.docstatus.isin([1, 2])
			& (payout.remarks == f"{REFUND_ORDER_REMARK_PREFIX}{order.name}")
			& (refund.amount > 0)
			& (entry.creation < payout.creation)
			& (entry.party_type == "Customer")
			& (entry.party == order.customer)
			& (entry.company == order.company)
			& (entry.payment_type == "Receive")
			& entry.docstatus.isin([1, 2])
			& (entry.paid_amount >= payout.paid_amount)
		)
		.run(as_dict=True)
	)
	by_request = {}
	for match in matches:
		by_request.setdefault(match.payment_request, {})[match.name] = match
	names = set()
	for candidates in by_request.values():
		if len(candidates) == 1:
			[capture] = candidates.values()
			if capture.docstatus == 1 and not capture.allocated:
				names.add(capture.name)
	return [entry for entry in read_capture_entries(names, for_update=for_update) if entry.docstatus == 1]


def get_refund_refusal(
	order, reason: str, total_refunded: float = 0.0, *, fully_refunded=False, pending=False
) -> dict:
	"""Carries the same keys as a refundable order, so callers never branch on which shape they got."""
	return {
		"manual": False,
		"version": None,
		"can_refund": False,
		"fully_refunded": fully_refunded,
		"pending": pending,
		"reason": reason,
		"currency": order.currency,
		"only_charges": False,
		"amount_refunded": total_refunded,
		"refundable_amount": 0.0,
		"remaining_captured": 0.0,
		"receipt": None,
		"receipt_conversion": None,
	}


def read_matching_receipts(receipts, *, for_update=False):
	if not receipts:
		return {}
	entry = frappe.qb.DocType("Payment Entry")
	with_reference = [row for row in receipts if row.reference_no]
	without_reference = [row.name or row.entry_name for row in receipts if not row.reference_no]
	matches = refund_receipt_groups(entry, with_reference) if with_reference else None
	if without_reference:
		matches = (
			entry.name.isin(without_reference)
			if matches is None
			else matches | entry.name.isin(without_reference)
		)
	query = (
		frappe.qb.from_(entry)
		.select(
			entry.name,
			entry.reference_no,
			entry.party_type,
			entry.party,
			entry.company,
			entry.mode_of_payment,
			entry.source_exchange_rate,
			entry.paid_amount,
			entry.paid_from_account_currency,
			entry.base_paid_amount,
		)
		.where(entry.payment_type == "Receive")
		.where(entry.docstatus == 1)
		.where(matches)
		.orderby(entry.creation, entry.name)
	)
	if for_update:
		query = query.for_update()
	groups = {}
	for row in query.run(as_dict=True):
		groups.setdefault(refund_receipt_key(row), []).append(row)
	return groups


def lock_receipt_gateway_requests(order_id):
	groups = read_matching_receipts(get_order_payments(order_id))
	receipt_names = {row.name for group in groups.values() for row in group}
	order_names = read_receipt_orders(order_id, receipt_names)
	requests = {row.name: row for row in read_gateway_requests(sorted(order_names), for_update=True)}
	references = {key[0] for key in groups if key[0]}
	if references:
		requests.update(
			(row.name, row) for row in read_gateway_requests((), for_update=True, references=references)
		)
	return groups, order_names, list(requests.values())


def read_receipt_orders(order_id, receipt_names, *, for_update=False):
	order_names = {cstr(order_id)}
	if receipt_names:
		references = frappe.db.get_values(
			"Payment Entry Reference",
			{
				"parent": ["in", sorted(receipt_names)],
				"reference_doctype": ["in", ["Sales Order", "Sales Invoice"]],
			},
			["reference_doctype", "reference_name"],
			as_dict=True,
			for_update=for_update,
		)
		order_names.update(row.reference_name for row in references if row.reference_doctype == "Sales Order")
		invoices = {row.reference_name for row in references if row.reference_doctype == "Sales Invoice"}
		if invoices:
			order_names.update(
				frappe.db.get_values(
					"Sales Invoice Item",
					{"parent": ["in", sorted(invoices)]},
					"sales_order",
					pluck=True,
					for_update=for_update,
					wait=False,
				)
			)
	return order_names - {"", None}


def refund_payments(order, allocation, requests, *, for_update=False):
	payments = list(allocation.payments) if allocation else []
	if not requests:
		return payments
	allocated_ids = {row["id"] for row in payments}
	captures = read_gateway_captures(
		order.name, allocated_ids, for_update=for_update, gateway_requests=requests, order=order
	)
	recovered = {row.name: row for row in captures if row.name not in allocated_ids}
	if recovered:
		# A verified capture can replace a missing reference after cancellation or amendment.
		# Existing allocations remain authoritative, including allocations to other orders.
		allocated_elsewhere = frappe.db.get_values(
			"Payment Entry Reference",
			{"parent": ["in", sorted(recovered)]},
			"parent",
			pluck=True,
			for_update=for_update,
		)
		for name in allocated_elsewhere:
			recovered.pop(name, None)
		rate = flt(order.conversion_rate) or 1
		for row in recovered.values():
			base = flt(row.base_paid_amount)
			amount = flt(row.paid_amount) if row.paid_from_account_currency == order.currency else base / rate
			row.entry_name = row.name
			payments.append(
				{
					"id": row.name,
					"entry": row,
					"base_amount": base,
					"amount": amount,
					"at": cstr(row.creation),
				}
			)
		payments.sort(key=lambda row: (row["at"], row["id"]))
	return payments


def receipt_refund_limit(payment, captures, balance, order_currency, order_rate):
	"""Cap a reversal in the receipt currency, then express its limit in order currency."""
	mode = payment.mode_of_payment
	currency = payment.paid_from_account_currency
	rate = flt(payment.source_exchange_rate) or 1
	conversion = convert_amount(1, order_currency, order_rate, currency, rate)
	cash = sum(payment_amount_in(row, currency, rate) for row in captures)
	mode_cash = sum(payment_amount_in(row, currency, rate) for row in captures if row.mode_of_payment == mode)
	used = sum(payment_amount_in(row, currency, rate) for row in balance.payouts)
	mode_used = sum(
		payment_amount_in(row, currency, rate)
		for row in balance.payouts
		if (balance.gateway if row.name in balance.mirrored else row.mode_of_payment) == mode
	)
	gateway_used = convert_amount(
		balance.gateway_only + balance.reserved,
		balance.gateway_currency,
		balance.gateway_rate,
		currency,
		rate,
	)
	mode_remaining = mode_cash - mode_used
	if mode == balance.gateway and balance.gateway_limit is not None:
		gateway_remaining = convert_amount(
			balance.gateway_limit, balance.gateway_currency, balance.gateway_rate, currency, rate
		)
		mode_remaining = min(mode_remaining - gateway_used, gateway_remaining)
	return min(cash - used - gateway_used, mode_remaining) / conversion, conversion


def is_nothing_due(order_id: str) -> bool:
	"""A fully discounted order took no payment, so cancelling it refunds nothing."""
	order = frappe.get_doc("Sales Order", order_id)
	precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	return flt(get_charge_amount(order), precision) == 0


def get_refund_status(
	order_id: str | int, *, for_update=False, gateway_requests=None, permitted_payments=None
) -> dict:
	"""Refund math for one order. Callers must authorize access first."""
	order = frappe.get_doc("Sales Order", order_id, for_update=for_update)
	captures = None
	if gateway_requests is None:
		requests = read_order_gateway_requests(order_id, for_update=for_update)
	else:
		locked_groups, locked_orders, requests = gateway_requests
		discovered = [row for group in locked_groups.values() for row in group]
		# Two orders sharing a reference should lock the same receipt rows before allocating their own.
		captures = read_matching_receipts(discovered, for_update=for_update)
	allocation = read_orders_payments_batch([order_id], orders=[order], for_update=for_update).get(
		cstr(order_id)
	)
	order_requests = [row for row in requests if cstr(row.ref_docname) == cstr(order_id)]
	payments = refund_payments(order, allocation, order_requests, for_update=for_update)
	if not payments and order.custom_ecommerce_payment_mode == COD_PAYMENT_MODE:
		return get_refund_refusal(
			# //// Neoffice — delivery no longer books the money: it is booked when the shop records the payment.
			order,
			_(
				"This order is paid on delivery: once delivered, it can be refunded when its payment is recorded."
			),
		)
	if not payments:
		if any(row.capture_payment_entry for row in order_requests):
			return get_refund_refusal(
				order, _("The recorded gateway receipt has no verified submitted replacement.")
			)
		if order.docstatus == 2 and any(row.order_ref for row in order_requests):
			return get_refund_refusal(
				order, _("The gateway receipt for this cancelled order could not be verified.")
			)
		return get_refund_refusal(order, _("No payment has been captured for this order yet."))

	precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	payable_total = flt(get_charge_amount(order), precision)
	if refunds.keeps_nothing(order):  # //// Neoffice — what was paid in excess goes back too
		payable_total = max(payable_total, sum(row["amount"] for row in payments))
	if captures is None:
		captures = read_matching_receipts([row["entry"] for row in payments])
		references = {key[0] for key in captures if key[0]}
		requests = read_gateway_requests((), references=references) if references else ()
	else:
		receipt_names = {row.name for group in captures.values() for row in group}
		locked_receipts = {row.name for row in discovered}
		order_names = read_receipt_orders(order_id, receipt_names, for_update=for_update)
		if (
			receipt_names - locked_receipts
			or order_names - locked_orders
			# //// Neoffice — a gift card's part is booked by journal: no Payment Entry of it to be locked.
			or any(
				row["id"] not in receipt_names and not row["entry"].get("booked_by_journal")
				for row in payments
			)
		):
			frappe.throw(_("Payments changed while preparing the refund. Please try again."))
	refund_entries = read_refund_entries(
		[row["entry"] for row in payments], for_update=for_update, permitted_payments=permitted_payments
	)
	gateway_refunds = read_refunds_by_request(requests, for_update=for_update)
	requests_by_ref = {row.order_ref: row for row in requests}
	rate = flt(order.conversion_rate) or 1
	total_refunded = displayed_refunded = 0.0
	pending = False
	receipt, receipt_limit, receipt_conversion = None, 0.0, None
	for key, group in group_receipt_payments(payments).items():
		payouts = refund_entries.get(key, ())
		group_captures = captures.get(key) or [row["entry"] for row in group]
		balance = settle_receipt_group(
			group,
			payouts,
			requests_by_ref.get(key[0]),
			gateway_refunds,
			cstr(order_id),
			rate,
			order.currency,
			captures=group_captures,
		)
		group_refunded = balance.gateway_refunded_in_order + sum(amount for _, _, amount in balance.entries)
		total_refunded += group_refunded
		displayed_refunded += balance.gateway_refunded_in_order + sum(
			amount for entry, _, amount in balance.entries if entry.get("visible", True)
		)
		pending |= balance.order_reserved > 0
		order_pending = convert_amount(
			balance.order_reserved, balance.gateway_currency, balance.gateway_rate, order.currency, rate
		)
		group_remaining = sum(row["amount"] for row in group) - group_refunded - order_pending
		if receipt is not None:
			continue
		for row in group:
			payment = row["entry"]
			# //// Neoffice — a gift card's part is booked by journal: no Payment Entry of it to give back online.
			if payment.get("booked_by_journal"):
				continue
			limit, conversion = receipt_refund_limit(payment, group_captures, balance, order.currency, rate)
			if flt(min(limit, group_remaining), precision) > 0:
				receipt, receipt_limit = payment.entry_name, min(limit, group_remaining)
				receipt_conversion = conversion
				break

	# //// Neoffice — a refund made at the desk carries the bank's own reference, not the capture's, so the provider's
	# engine never reads it: what paid back the order's invoices and credit notes, or was booked for it, counts all the
	# same, once. Upstream counts the payouts of the capture's reference only.
	counted = {entry["name"] for rows in refund_entries.values() for entry in rows}
	for name, amount in refunds.get_desk_refunds(order, [row["entry"] for row in payments], counted).items():
		total_refunded += amount - refunds.get_what_was_freed(name, amount)  # //// Neoffice — said there
		if permitted_payments is None or name in permitted_payments:
			displayed_refunded += amount

	total_refunded = flt(total_refunded, precision)
	displayed_refunded = flt(displayed_refunded, precision)
	remaining_captured = flt(sum(row["amount"] for row in payments) - total_refunded, precision)
	refundable_amount = flt(min(payable_total - total_refunded, remaining_captured, receipt_limit), precision)

	if remaining_captured <= 0:
		return get_refund_refusal(
			order,
			_("This order has already been refunded in full."),
			displayed_refunded,
			fully_refunded=True,
			pending=pending,
		)
	if refundable_amount <= 0:
		refusal = get_refund_refusal(
			order, _("This order cannot be refunded."), displayed_refunded, pending=pending
		)
		return {**refusal, "remaining_captured": remaining_captured}

	# //// Neoffice — a cancelled or closed order offers what its credit notes owe, nothing more: on an invoice
	# shared with another order, a part of the money received is that other order's. The screens, the desk and the
	# refund itself read this one number. Upstream counts the money received alone. The notes count in the books'
	# currency, the status in the order's.
	if refunds.get_invoices(order_id) and (order.status == "Closed" or refunds.is_cancelled(order)):
		with system_user_session():
			# //// Neoffice — the credit notes count in the books' currency, the status in the order's.
			owed = refunds.get_credit_to_give(order_id)
		refundable_amount = flt(min(refundable_amount, owed / (flt(receipt_conversion) or 1)), precision)
		if refundable_amount <= refunds.CENT:
			# //// Neoffice — an order whose credit notes are all paid back says it is refunded in full.
			return get_refund_refusal(
				order,
				_("This order has already been refunded in full."),
				displayed_refunded,
				fully_refunded=True,
				pending=pending,
			)

	capture = frappe.db.get_value(
		"Payment Entry",
		receipt,
		["mode_of_payment", "reference_no", "paid_from_account_currency", "paid_to_account_currency"],
		as_dict=True,
		for_update=for_update,
	)
	if capture.paid_from_account_currency != capture.paid_to_account_currency:
		return get_refund_refusal(
			order,
			_("This payment crossed currencies; refund it from the accounts desk instead."),
			displayed_refunded,
			pending=pending,
		)
	gateway_request = refund_gateway(capture, for_update=for_update)
	version = sha256_hash(
		frappe.as_json(
			[
				order.name,
				receipt,
				order.currency,
				refundable_amount,
				receipt_conversion,
				total_refunded,
				pending,
				gateway_request,
				capture.mode_of_payment,
				capture.reference_no,
			]
		)
	)
	only_charges = total_refunded >= flt(order.net_total, precision)

	return {
		"version": version,
		"manual": not gateway_request,
		"can_refund": True,
		"fully_refunded": False,
		"pending": pending,
		"reason": None,
		"currency": order.currency,
		"only_charges": only_charges,
		"amount_refunded": displayed_refunded,
		"refundable_amount": refundable_amount,
		"remaining_captured": remaining_captured,
		"receipt": receipt,
		"receipt_conversion": receipt_conversion,
	}
