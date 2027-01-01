# //// Neoffice — added file (no upstream equivalent)
"""Money a provider may already have given back and the books do not show: found before anything else is paid, and booked as
it is. The refund plan cannot do it, since it counts that money as gone."""

import frappe
from frappe import _
from frappe.utils import cstr, flt, fmt_money, sha256_hash

from commera import refunds
from commera.commera_payment_gateways.connectors import get_gateway_class
from commera.commera_payment_gateways.payment_entry import read_gateway_requests, read_order_gateway_requests
from commera.commera_swiss_payments.gateway import IntentGateway
from commera.orders import shared_receipts
from commera.orders.neo_refunds import get_books_rate, is_full_refund
from commera.orders.payments import can_record_payment
from commera.orders.refunds import (
	get_order_payments,
	get_refund_status,
	lock_receipt_gateway_requests,
	submit_refund_payment_entry,
)
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session

RECEIPT_FIELDS = ["name", "reference_no", "paid_from_account_currency", "paid_to_account_currency"]
RECEIPT_FIELDS += ["party_type", "party", "company"]
REQUEST, INVOICE = "Gateway Payment Request", "Sales Invoice"


def get_sent_refund(order_id: str, for_update: bool = False):
	"""The first one of the order, else one of another order paid with it, or None."""
	elsewhere = None
	for sent in read_sent_refunds(order_id, for_update):
		if not sent.elsewhere:
			return sent
		elsewhere = elsewhere or sent
	return elsewhere


def read_sent_refunds(order_id: str, for_update: bool = False):
	"""Each payment's oldest first. `receipt` is the payment it gives back, `worth` its amount in the books, `doubt` why it is
	not written down here, `elsewhere` the order it is for, `shared` if nobody can say which, `by_hand` what may show it."""
	for request in read_payment_requests(order_id):
		unbooked = refunds.get_unbooked_refunds(request.name, for_update)
		if request.out_of_reach:
			unbooked = [row for row in unbooked if row.reference == order_id]
		if not unbooked and (request.out_of_reach or not went_back_by_itself(request)):
			continue
		if request.get("ref_doctype") == INVOICE and not is_its_money(order_id, request):
			continue
		receipt = read_receipt(request)
		if not unbooked and is_settled_by_hand(order_id, request, receipt):
			continue
		for sent in unbooked or [frappe._dict(amount=0)]:
			yield describe(order_id, request, sent, receipt)


def read_payment_requests(order_id: str) -> list:
	"""Those that name the order, and those that paid it under another name."""
	requests = {row.name: row for row in read_order_gateway_requests(order_id)}
	references = {row.reference_no for row in get_order_payments(order_id) if row.reference_no}
	if references:  # one payment can pay several orders and name another one
		requests.update({row.name: row for row in read_gateway_requests((), references=references)})
	# One made from the account may stay on its invoice (invoice_payments.follow_the_order), where neither looks.
	invoices = frappe.get_all("Sales Invoice Item", {"sales_order": order_id}, pluck="parent", distinct=True)
	either = {"ref_docname": invoices, "order_ref": sorted(references)}
	either = {field: ["in", values] for field, values in either.items() if values}
	fields = ["name", "ref_doctype", "ref_docname", "gateway", "order_ref", "amount", "currency_code"]
	if either:
		rows = frappe.get_all(REQUEST, {"ref_doctype": INVOICE}, fields, or_filters=either, order_by="name")
		requests.update({row.name: row for row in rows})
	# A cancel takes the order off a payment of several: what a provider gave back for it is still to be written here.
	asked = {"reference": order_id, "status": ["!=", "Failed"]}
	asked = {*frappe.get_all("Gateway Refund", asked, pluck="payment_request")} - {*requests}
	if asked:
		for row in frappe.get_all(REQUEST, {"name": ["in", sorted(asked)]}, fields, order_by="name"):
			requests[row.name] = row.update(out_of_reach=True)
	return list(requests.values())


def is_its_money(order_id: str, request) -> bool:
	"""The accountant may have moved it to another order. It may pay nothing: the invoice was settled meanwhile."""
	request.pays = read_orders_it_pays(request)
	if request.pays != {None}:
		return order_id in request.pays
	# It already holds the order (refunds.require_no_loose_money), unless a payment out makes up for it.
	return abs(sum(row.amount for row in read_loose_payments(order_id))) > refunds.CENT


def read_loose_payments(order_id: str) -> list:
	fields = ["customer", "company", "transaction_date", "creation"]
	return refunds.get_loose_payments(frappe.db.get_value("Sales Order", order_id, fields, as_dict=True))


def read_payments_out_of_none(order_id: str, receipt) -> list:
	"""Those to the customer that name no order, not even once reconciled with the payment. No provider's refund made them."""
	rows = {row.name: -row.amount for row in read_loose_payments(order_id) if row.amount < 0}
	if receipt:
		filters = {"parent": receipt.name, "reference_doctype": "Payment Entry"}
		fields = ["reference_name", "allocated_amount"]
		for row in frappe.get_all("Payment Entry Reference", filters, fields):
			rows[row.reference_name] = flt(row.allocated_amount)
	tied = frappe.get_all(
		"Gateway Refund", {"payment_entry": ["in", list(rows) or [""]]}, pluck="payment_entry"
	)
	return [frappe._dict(name=name, paid_amount=paid) for name, paid in rows.items() if name not in tied]


def read_orders_it_pays(request) -> set:
	"""The orders this money is for, by what it pays today. None is one of them when a part of it is for no order."""
	pays = set()
	# Under any mode of payment: recorded again under another one, it is the same money.
	received = {"reference_no": request.order_ref, "payment_type": "Receive", "docstatus": 1}
	fields = ["name", "unallocated_amount", refunds.SALES_ORDER_FIELD]
	for entry in frappe.get_all("Payment Entry", received, fields):
		papers = frappe.get_all("Payment Entry Reference", {"parent": entry.name}, pluck="reference_name")
		for paper in papers:
			pays.update(refunds.get_meant_orders(paper) or [None])
		if not papers or flt(entry.unallocated_amount) > refunds.CENT:
			order = entry[refunds.SALES_ORDER_FIELD] or None
			pays.add(order)  # detached from an invoice, it keeps its order
			if order and owes_less_than_it_holds(order):
				pays.add(None)
	return pays


def owes_less_than_it_holds(order: str) -> bool:
	"""An invoice issued again for less, or paid twice: what the order's payments have left does not all go onto its
	invoices (refunds.set_money_against_invoices)."""
	invoices = refunds.get_invoices(order)
	owed = frappe.get_all(INVOICE, {"name": ["in", invoices or [""]]}, pluck="outstanding_amount")
	filters = {refunds.SALES_ORDER_FIELD: order, "payment_type": "Receive", "docstatus": 1}
	left = frappe.get_all("Payment Entry", filters, pluck="unallocated_amount")
	return bool(invoices) and sum(map(flt, left)) - sum(max(flt(row), 0) for row in owed) > refunds.CENT


def count_uncounted(order_id: str, reference: str | None = None) -> float:
	"""What went back of these payments, of one of them with `reference`, in the books and not rounded."""
	rows = read_uncounted(order_id)
	return sum(row.amount / row.rate for row in rows if reference in (None, row.paid_with))


def read_uncounted(order_id: str) -> list:
	"""What went back of the payments that stay on an invoice, or whose request names another order it pays too: the refund plan
	still counts it as this order's money."""
	rows = [row for row in read_sent_refunds(order_id, for_update=True) if is_known(row)]
	return [row for row in rows if row.on_invoice or row.named_order != order_id]


def describe(order_id: str, request, sent, receipt):
	rate = refunds.get_provider_rate(request.currency_code, request.amount, receipt) if receipt else 1
	sent.update(
		{"gateway": request.gateway, "receipt": receipt, "worth": flt(sent.amount / rate, 2), "rate": rate}
	)
	sent.update({"paid_with": request.order_ref, "named_order": request.ref_docname})
	currency = receipt.paid_from_account_currency if receipt else request.currency_code
	sent.said = fmt_money(sent.worth, currency=currency)
	sent.credit_note = sent.reference if frappe.db.exists("Sales Invoice", sent.reference) else None
	sent.on_invoice = request.get("ref_doctype") == INVOICE
	orders = refunds.get_meant_orders(sent.reference)
	if sent.on_invoice and not (len(orders) == 1 and orders[0] in request.pays):
		orders = sorted(request.pays - {None})
		sent.shared = request.pays != {order_id}
	sent.elsewhere = None if sent.shared else find_other_order(order_id, orders or [request.ref_docname])
	sent.doubt = find_doubt(sent)
	among = orders if sent.shared else [order_id]
	of_none = read_payments_out_of_none(order_id, receipt) if sent.shared and None in request.pays else []
	nobody_can = sent.shared or not receipt  # write it down from the order
	receipt = receipt or read_receipt(request, any_mode=True)
	if not sent.name and receipt:
		by_hand = [row.name for order in among for row in read_payments_by_hand(order, receipt)]
		by_hand += [row.name for row in of_none]
		sent.by_hand = ", ".join(dict.fromkeys(by_hand))
		if sent.by_hand and nobody_can:
			sent.doubt = write_it_by_hand(sent)
		elif sent.by_hand:
			sent.doubt = _(
				"{0} sent money back by itself, and {1} may already show it. The same money: cancel {1} and start again."
				" Other money: use Refund on the order for exactly what {0} sent."
			).format(sent.gateway, sent.by_hand)
	elif nobody_can and receipt and sent.status == "Processed" and not sent.elsewhere:
		if entry := find_payment_by_hand(among, sent, receipt, of_none):
			sent.by_hand = entry
			sent.doubt = write_it_by_hand(sent)
	elif not sent.doubt and (entry := find_payment_by_hand(among, sent, receipt)):
		sent.by_hand = entry
		sent.doubt = _(
			"{0} was given back by {1}, and {2} already shows a payment of that amount. The same money: cancel {2}"
			" and start again. Other money: use Refund on the order."
		).format(sent.said, sent.gateway, entry)
	return sent


def read_receipt(request, any_mode: bool = False):
	received = {"reference_no": request.order_ref, "payment_type": "Receive", "docstatus": 1}
	if not any_mode:
		received["mode_of_payment"] = request.gateway
	return frappe.db.get_value("Payment Entry", received, RECEIPT_FIELDS, as_dict=True)


def went_back_by_itself(request) -> bool:
	"""The payments app read that the provider gave the money back, and no refund of the shop's made it so."""
	gateway = get_gateway_class(request.gateway)
	if gateway is None or not issubclass(gateway, IntentGateway):
		return False
	if frappe.db.exists("Gateway Refund", {"payment_request": request.name, "status": ["!=", "Failed"]}):
		return False
	return is_given_back(request.order_ref)


def is_settled_by_hand(order_id: str, request, receipt) -> bool:
	"""Nobody knows how much went back by itself. Who paid by hand since then wrote it down, and once all the money is back
	nothing more can leave. What was paid by hand before that is other money."""
	if receipt and read_payments_by_hand(order_id, receipt, since=read_when_it_went_back(request)):
		return True
	with latest_committed_reads():
		return bool(get_refund_status(order_id).get("fully_refunded"))


def read_when_it_went_back(request):
	return frappe.db.get_value("Payment Intent", request.order_ref, "completed_at")


def is_given_back(payment_intent: str) -> bool:
	return frappe.db.get_value("Payment Intent", payment_intent, "status") == "refunded"


def find_other_order(order_id: str, orders: list) -> str | None:
	"""One payment can pay several orders: this money is for the one it was asked for, else the one the payment names."""
	return None if order_id in orders else orders[0]


def find_doubt(sent) -> str | None:
	if not sent.name and (sent.shared or not sent.receipt):
		return write_it_by_hand(sent)
	if not sent.name:
		return _(
			"{0} sent money back by itself: check the amount there, then use Refund on the order for exactly that amount."
		).format(sent.gateway)
	if sent.status != "Processed" and sent.refund_id:
		return _("{0} was sent back by {1}, which has not confirmed it yet.").format(sent.said, sent.gateway)
	if sent.status != "Processed":
		return refunds.never_answered(sent.said, sent.gateway, sent.name)
	if sent.elsewhere:
		return _(
			"{0} was given back by {1} and is not in the books: use Refund on the order {2} first."
		).format(sent.said, sent.gateway, sent.elsewhere)
	if sent.shared or not sent.receipt:  # recorded again under another mode of payment, or cancelled
		return _(
			"{0} was already given back by {1} and is not in the books: write a payment to the customer with the mode of"
			" payment {1} and the reference {2}."
		).format(sent.said, sent.gateway, sent.paid_with)
	if sent.receipt.paid_from_account_currency != sent.receipt.paid_to_account_currency:
		return _("This payment crossed currencies; refund it from the accounts desk instead.")
	return None


def write_it_by_hand(sent) -> str:
	"""Refund on the order cannot write it down: nobody knows how much, and it gives back another payment first."""
	if sent.by_hand:
		return _(
			"{0} sent money back by itself, and {1} may already show it. The same money: cancel {1} and start again."
			" Other money: write a payment to the customer with the mode of payment {0} and the reference {2}."
		).format(sent.gateway, sent.by_hand, sent.paid_with)
	return _(
		"{0} sent money back by itself: check the amount there, then write a payment to the customer with the mode of"
		" payment {0} and the reference {1}."
	).format(sent.gateway, sent.paid_with)


def already_given_back(sent) -> str:
	return _("{0} was already given back by {1} and is not in the books: settle that one first.").format(
		sent.said, sent.gateway
	)


def read_payments_by_hand(order_id: str, receipt, since=None) -> list:
	"""The payments out of this order that no provider's refund made, oldest first. `since`: written after that time."""
	order = frappe.db.get_value(
		"Sales Order", order_id, ["name", "currency", "conversion_rate"], as_dict=True
	)
	names = list(refunds.get_desk_refunds(order, [receipt], counted=()))
	tied = frappe.get_all("Gateway Refund", {"payment_entry": ["in", names or [""]]}, pluck="payment_entry")
	filters = {"name": ["in", sorted(set(names) - set(tied)) or [""]]}
	if since:
		filters["creation"] = [">", since]
	fields = ["name", "paid_amount", "reference_no"]
	rows = frappe.get_all("Payment Entry", filters, fields, order_by="creation asc")
	for row in rows:
		# What gives back a payment the cancel freed is no refund of the others (shared_receipts.py).
		if not shared_receipts.is_for(receipt, row):
			row.paid_amount -= refunds.get_what_was_freed(row.name, row.paid_amount)
	return [row for row in rows if row.paid_amount > refunds.CENT]


def find_payment_by_hand(orders: list, sent, receipt, of_none=()) -> str | None:
	"""One of the same amount: the accountant may have written this refund down."""
	# One the shop asked for: what was paid before it is other money.
	since = sent.creation if sent.reference else None
	by_hand = [row for order in orders for row in read_payments_by_hand(order, receipt, since)]
	for entry in [*by_hand, *of_none]:
		if abs(flt(entry.paid_amount) - sent.worth) <= refunds.TOLERANCE:
			return entry.name
	return None


def require_not_written(order_id: str, request):
	"""A provider that gives a payment back once already did, and a person wrote it down: it would be booked again, unsent."""
	receipt = read_receipt(request) if went_back_by_itself(request) else None
	if not receipt:
		return
	if entries := read_payments_by_hand(order_id, receipt, since=read_when_it_went_back(request)):
		if not (frappe.has_permission("Payment Entry", "read") or can_record_payment(order_id)):
			frappe.throw(_("Contact the store to cancel this order and arrange a manual refund."))
		frappe.throw(
			_(
				"{0} already gave this payment back, and {1} shows it in the books: give the rest back another way."
			).format(request.gateway, entries[0].name)
		)


# ---- on the order's own page ----


def describe_for_the_order(order_id: str, sent) -> dict:
	"""What Refund offers on the order while this one is not in the books, in the order's currency."""
	order = frappe.get_doc("Sales Order", order_id)
	amount = sent.worth / get_books_rate(order, sent.receipt.paid_from_account_currency)
	amount = flt(amount, frappe.get_precision("Sales Order", "grand_total", order.currency))
	warning = None
	if sent.by_hand:
		warning = _("{0} already shows a payment of {1}. If it is the same money, cancel {0} first.").format(
			sent.by_hand, sent.said
		)
	return {
		"can_refund": True,
		"manual": False,
		"only_charges": False,
		"reason": None,
		"refundable_amount": amount,
		"sent_by": sent.gateway,
		"warning": warning,
		"version": sha256_hash(frappe.as_json([order_id, sent.name, amount, cstr(sent.by_hand)])),
	}


def read_for_the_order(order_id: str, status: dict) -> dict:
	"""What the order's page adds to its refund status: the one to write down, or why nobody can yet."""
	sent = get_sent_refund(order_id)
	if is_known(sent) and (sent.by_hand or not sent.doubt):
		return describe_for_the_order(order_id, sent)
	if sent and not sent.name:
		asks = is_next(sent, status)
		return ask_how_much(sent, status) if asks else refuse_until_settled(write_it_by_hand(sent))
	# One the provider never answered: Refund asks what became of it.
	if sent and sent.status != "Processed" and not sent.refund_id:
		return {"doubt": sent.doubt}
	return refuse_until_settled(sent.doubt) if sent else {}


def refuse_until_settled(doubt: str) -> dict:
	"""Refund is not offered until then: it would refuse, and somebody would pay by hand what already went back."""
	return {"doubt": doubt, "can_refund": False}


def is_next(sent, status: dict) -> bool:
	"""Refund on the order gives back one payment at a time: this one is the next, and has money left."""
	if sent.shared or not sent.receipt:
		return False
	return bool(status["can_refund"] and status["receipt"] == sent.receipt.name)


def ask_how_much(sent, status: dict) -> dict:
	"""The provider gave money back and does not say how much: who reads it there writes it, up to what is left."""
	return {
		"manual": False,
		"only_charges": False,
		"sent_by": sent.gateway,
		"ask_amount": True,
		"warning": sent.doubt if sent.by_hand else None,
		"version": sha256_hash(frappe.as_json([status["version"], sent.gateway, cstr(sent.by_hand)])),
	}


def require_its_amount(order_id: str, sent, amount: float | None, expected_version: str | None) -> str:
	"""Refund on the order, for money whose amount nobody knows: only from the page that asked for it. The balance's version."""
	with latest_committed_reads():
		status = get_refund_status(order_id)
	if not is_next(sent, status):  # the amount would be booked on the order's other payment
		frappe.throw(write_it_by_hand(sent))
	if amount is None or expected_version is None:
		frappe.throw(sent.doubt)
	if expected_version != ask_how_much(sent, status)["version"]:
		frappe.throw(_("This refund has changed. Review the latest balance and try again."))
	return status["version"]


def is_known(sent) -> bool:
	"""The provider said how much left, for this order, and the payment it gives back is in the books."""
	if not (sent and sent.name and sent.status == "Processed" and sent.receipt):
		return False
	return not (sent.elsewhere or sent.shared)


def write_down(order_id: str, sent, amount: float | None = None, expected_version: str | None = None) -> str:
	"""Refund on the order: what the provider already gave back is booked, nothing is sent."""
	if sent.doubt and not (sent.by_hand and expected_version):  # the page says it before asking
		frappe.throw(sent.doubt)
	page = describe_for_the_order(order_id, sent)
	if expected_version is not None and expected_version != page["version"]:
		frappe.throw(_("This refund has changed. Review the latest balance and try again."))
	if amount is not None and abs(flt(amount) - page["refundable_amount"]) > refunds.CENT:
		frappe.throw(refunds.refund_exactly(page["refundable_amount"]))
	# This money is counted as gone already, but for an invoice's: full when nothing is left after it.
	full = is_full_refund(order_id, count_uncounted(order_id), sent.receipt)
	if refunds.get_invoices(order_id):
		with system_user_session():
			refunds.set_money_against_invoices(order_id)
			refunds.require_credit(order_id, sent.worth, full)
	payout = book_sent_refund(order_id, sent, sent.credit_note, full=full)
	shared_receipts.note_a_late_refund(order_id, payout, sent.receipt.name)
	return payout


def write_down_all(order_id: str):
	"""A cancelled order: its credit notes are made, or its money is an advance again."""
	# Read again each time: what is booked is no longer one of them.
	while sent := next((row for row in read_sent_refunds(order_id, for_update=True) if is_known(row)), None):
		if sent.doubt:
			frappe.throw(sent.doubt)
		book_sent_refund(order_id, sent, sent.credit_note)


def book_sent_refund(order_id: str, sent, credit_note: str | None, full: bool = False) -> str:
	"""The payment out of a refund the provider made, on the credit note it pays. The caller holds the order's lock."""
	with latest_committed_reads():
		requests = lock_receipt_gateway_requests(order_id)[2]
		frappe.db.get_value("Sales Order", order_id, "name", for_update=True)
		refund = frappe.get_doc("Gateway Refund", sent.name, for_update=True)
		booked = refund.payment_entry and frappe.db.get_value(
			"Payment Entry", refund.payment_entry, "docstatus"
		)
	if booked == 1 or refund.status != "Processed":  # another page wrote it down meanwhile
		frappe.throw(_("This refund has changed. Review the latest balance and try again."))
	with system_user_session():
		refunds.set_money_against_invoices(order_id)
	return submit_refund_payment_entry(
		order_id,
		frappe.get_doc("Payment Entry", sent.receipt.name),
		sent.worth,
		provider_refund=refund,
		full=full,
		gateway_requests=requests,
		credit_note=credit_note,
	)
