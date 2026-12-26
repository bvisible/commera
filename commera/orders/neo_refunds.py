# //// Neoffice — added file (no upstream equivalent)
"""The money of a cancelled or a credited order: what is given back, by whom, written before the provider is asked."""

import frappe
from frappe import _
from frappe.utils import flt

from commera import refunds
from commera.cart_charges import get_charge_amount
from commera.core import latest_committed_reads, system_user_session
from commera.discounts.neo_usage import release_discount_uses
from commera.orders import early_discount
from commera.orders import refunds as upstream
from commera.orders.payments import can_record_payment, require_payment_permission
from commera.orders.status import update_sales_order_ecommerce_status
from commera.sdk import STORE_ORDER_TYPE


# An order is closed by a credit note: it says so, where upstream says it cannot be cancelled while Closed.
# A second cancel would credit the invoice again.
def validate_can_cancel(order_doc):
	if order_doc.docstatus <= 1 and (
		order_doc.status == "Closed" or order_doc.custom_ecommerce_status == "Cancelled"
	):
		frappe.throw(_("Order already closed!"))
	upstream.validate_can_cancel(order_doc)


def cancel_held_order(order_id: str) -> float:
	"""upstream's cancel_shopper_order, under the order's lock. Returns what it wrote as paid back though nobody has
	sent it, in the order's currency: the shop is told of it (order_notice.py)."""
	with latest_committed_reads():
		gateway_requests = upstream.lock_receipt_gateway_requests(order_id)
		quotations = frappe.db.get_values(
			"Sales Order Item", {"parent": order_id}, "prevdoc_docname", pluck=True
		)
		if names := sorted({name for name in quotations if name}):
			frappe.db.get_values("Quotation", {"name": ["in", names]}, "name", for_update=True)
		order_doc = frappe.get_doc("Sales Order", order_id, for_update=True)
		validate_can_cancel(order_doc)
		# money that may be this order's is tied first, or the cancel could leave it unpaid.
		refunds.require_no_loose_money(order_doc)
		# upstream refuses an invoice shared with another order and cancels the invoices. Here an
		# invoice is never cancelled: a credit note takes back each order's own share of it (refunds.get_order_shares),
		# so a shared invoice needs no refusal and its items no lock.
		invoiced = bool(refunds.get_invoices(order_id))

	cancelling = False
	try:
		# the money that came in goes back. Upstream plans it for every order but cash on delivery,
		# and a prepaid order nobody paid yet is refused there: it is cancelled here with nothing to give back.
		money = plan_the_money_back(order_id, gateway_requests)

		# who may give an order's money back: a desk order's money and books are not its author's
		# to give back, and staff who write orders could give theirs the shop's type.
		desk = order_doc.order_type != STORE_ORDER_TYPE or frappe.has_permission("Sales Order", "create")
		# what a provider gave back and the books do not show: written down once the order is undone.
		sent = read_what_to_write(order_id, desk)
		if (money or sent or invoiced) and desk:
			require_payment_permission(order_id)

		if invoiced:
			# an invoiced order is undone by a credit note, never by cancelling its invoice: ERPNext
			# keeps both and the order is closed (commera/refunds.py). The money on its invoices is set first, and
			# what the credit notes can no longer take back whole refuses the cancel before anything moves.
			with system_user_session():
				# the money on the invoices is set before the credit notes are counted (commera/refunds.py).
				refunds.set_money_against_invoices(order_id)
				refunds.require_whole_credit(order_id)
				# a payout the provider failed holds its credit note paid: cancelled first, so the note owes its money again.
				if money:
					# A payout the provider failed holds its credit note paid: it is cancelled first, as it
					# would be by the refund itself, so that the note owes its money again.
					upstream.cancel_failed_refund_entries(money[0], gateway_requests[2])
			# what a provider already sent takes its part of the credit notes.
			money = limit_to_credit(order_id, money, already_sent=sent)
			cancelling = True
			# An app that refuses a cancellation is asked before any money moves.
			order_doc.run_method("before_cancel")
			# the order is undone by a credit note: provider asked first, note, payout, order closed (cancel_by_credit_note).
			cancel_by_credit_note(order_doc, money, gateway_requests)
			return 0.0

		provider_refund = None
		if money:
			# the provider is asked before the order is cancelled: a refusal leaves it as it was.
			provider_refund, order_doc, gateway_requests = ask_the_provider_for_a_cancel(order_doc, money)

		order_doc.flags.ignore_permissions = True
		cancelling = True
		# Ownership is checked above. ERPNext's get_item_details checks Item permission directly on
		# submit, which a shopper lacks and ignore_permissions does not reach.
		# the whole of the order's money, said before the cancel: a transfer that paid several orders
		# loses this order's part with it, and what is out of the order's reach goes back at once (see below).
		whole, conversion = get_the_whole_of_its_money(order_id) if money or sent else (0.0, 1.0)
		with system_user_session():
			left_reach = refunds.note_freed_money(order_id)  # what the cancel detaches stays this order's
		if not money and min(whole, left_reach) > refunds.CENT:
			from commera.orders.sent_refunds import already_given_back, get_sent_refund

			# Nothing would write what the cancel detaches: once Refund on the order has written that one, the cancel does.
			refuse_to_cancel(order_id, desk, already_given_back(get_sent_refund(order_id)))
		with system_user_session():
			order_doc.flags.commera_cancel = True  # voids its Payment Request (refunds.py)
			if order_doc.docstatus == 1:
				order_doc.cancel()
			elif order_doc.docstatus == 0:
				order_doc.submit()
				order_doc.reload()
				order_doc.cancel()
		cancelling = False
		# The on_cancel hook only enqueues this, so the page would reload onto the old status.
		update_sales_order_ecommerce_status(order_id)

		# what a provider gave back is booked as paid out at once. Money nobody has sent back (a
		# transfer, cash) stays this order's, for the merchant to give back once it is sent: unless the cancel took
		# a part of it out of the order's reach (a transfer that paid several orders).
		# a part of the order's money left its reach with the cancel (a transfer that paid several
		# orders): all of the order's money goes back at once, as it did before the receipts were read one by one.
		out_of_reach = bool(money and left_reach > refunds.CENT and not provider_refund)
		written_unsent = 0.0
		if money and (provider_refund or out_of_reach or not keeps_its_money(order_id, money)):
			amount = max(money[1], whole) if out_of_reach else money[1]
			# the payout carries the locked gateway requests, so a failed one is cancelled first.
			upstream.submit_refund_payment_entry(
				order_id,
				money[0],
				amount,
				provider_refund=provider_refund,
				gateway_requests=gateway_requests[2],
			)
			if not provider_refund:
				written_unsent = flt(amount / conversion, 2)
		if sent:
			write_down_sent_refunds(order_id)
		return written_unsent
	except Exception as error:
		# A refusal from the order's own cancel (an app's before_cancel) is meant for the user, not a bug.
		if not (cancelling and isinstance(error, frappe.ValidationError)):
			frappe.log_error(
				title="Order cancellation failed", reference_doctype="Sales Order", reference_name=order_id
			)
		raise


# The plan counts this money as gone: without it the cancel would leave it owed to the customer.
def read_what_to_write(order_id: str, desk: bool) -> float:
	from commera.orders.sent_refunds import read_sent_refunds

	worth = 0.0
	for sent in read_sent_refunds(order_id, for_update=True):
		if sent.name and sent.elsewhere and sent.named_order != order_id:
			continue  # another order's money: the plan counts it as gone for the order the payment names only
		if sent.doubt:
			refuse_to_cancel(order_id, desk, sent.doubt)
		worth += sent.worth
	return worth


def refuse_to_cancel(order_id: str, desk: bool, why: str):
	"""Who may not record a payment reads nothing of the money."""
	if desk:
		require_payment_permission(order_id)
	if can_record_payment(order_id):
		frappe.throw(why)
	frappe.throw(_("Contact the store to cancel this order and arrange a manual refund."))


def write_down_sent_refunds(order_id: str):
	from commera.orders.sent_refunds import write_down_all

	write_down_all(order_id)


# Everything the order holds, in the receipt's currency: what a cancel gives back when a part of it
# leaves the order's reach, where the status offers one receipt's worth at a time. With the receipt's conversion.
def get_the_whole_of_its_money(order_id: str) -> tuple[float, float]:
	with latest_committed_reads():
		status = upstream.get_refund_status(order_id)
	if not status["can_refund"]:
		return 0.0, 1.0
	from commera.orders.sent_refunds import count_uncounted

	conversion = flt(status["receipt_conversion"]) or 1.0
	return flt(status["remaining_captured"]) * conversion - count_uncounted(order_id), conversion


# What a cancel gives back: the whole of the order's money, or nothing when nobody has paid it.
def plan_the_money_back(order_id: str, gateway_requests) -> tuple | None:
	with latest_committed_reads():
		status = upstream.get_refund_status(order_id, for_update=True, gateway_requests=gateway_requests)
	# money no provider can give back (a transfer, cash) is not a reason to refuse: it stays the order's.
	if not (status["pending"] or status["can_refund"]):
		return None
	from commera.orders.sent_refunds import count_uncounted

	plan = upstream.get_refund_plan(order_id, gateway_requests=gateway_requests, cancelling=True)
	gone = count_uncounted(order_id, plan[0].reference_no) if plan else 0.0
	if not gone:
		return plan
	left = plan[1] - gone
	return (plan[0], left) if left > refunds.CENT else None


# The cancelled order still finds all the money it was to give back. A transfer that paid several
# orders is detached from it by the cancel, wholly or in part: the merchant could not find that money after.
def keeps_its_money(order_id: str, money: tuple) -> bool:
	status = upstream.get_refund_status(order_id)
	# the status counts in the order's currency, the plan in the receipt's: both are brought to the receipt's.
	# The status counts in the order's currency, the plan in the receipt's.
	kept = flt(status["refundable_amount"]) * flt(status["receipt_conversion"] or 1)
	return bool(status["can_refund"]) and flt(kept - money[1], 2) >= -refunds.CENT


# The provider takes seconds and its call commits, releasing every row it held: the order's money
# lock keeps every other gesture out meanwhile, then the rows are locked again, in upstream's order.
def ask_the_provider_for_a_cancel(order_doc, money: tuple) -> tuple:
	provider_refund = refunds.ask_the_provider(order_doc.name, *money, besides=True)
	# the rows are locked again after the provider's call, which committed and released them.
	with latest_committed_reads():
		gateway_requests = upstream.lock_receipt_gateway_requests(order_doc.name)
		locked = frappe.get_doc("Sales Order", order_doc.name, for_update=True)
		validate_can_cancel(locked)
	return provider_refund, locked, gateway_requests


# No more goes back than the order's credit notes can owe: a note already paid back stays so.
def limit_to_credit(order_id: str, money: tuple | None, already_sent: float = 0.0) -> tuple | None:
	if not money:
		return None
	capture, amount = money
	with system_user_session():  # already_sent: booked beside this one
		amount = min(amount, refunds.get_credit_to_give(order_id) - already_sent)
	return (capture, amount) if amount > refunds.CENT else None


# An invoiced order keeps its invoice: a credit note, the money back, the order closed.
def cancel_by_credit_note(order_doc, money: tuple | None, gateway_requests):
	order_id = order_doc.name
	provider_refund = None
	if money:
		# the provider is asked before any credit note is made: a refusal leaves the order as it was.
		provider_refund, order_doc, gateway_requests = ask_the_provider_for_a_cancel(order_doc, money)

	with system_user_session():
		refunds.credit_the_rest(order_id)
	# The credit note waits for the money that nobody has sent back: a provider's is booked at once.
	if provider_refund:
		# what the provider gave back is booked at once, with the locked gateway requests.
		upstream.submit_refund_payment_entry(
			order_id, *money, provider_refund=provider_refund, gateway_requests=gateway_requests[2]
		)
	write_down_sent_refunds(order_id)  # see read_what_to_write
	with system_user_session():
		# the order's Payment Requests are voided once its money is settled.
		refunds.void_payment_requests(order_id)
		refunds.close_order(order_doc)
		# The order is closed, not cancelled: no hook gives its discount codes back.
		release_discount_uses(order_doc)
	update_sales_order_ecommerce_status(order_id)


# `expected_version`: the balance the merchant read, checked under the locks as upstream does.
def build_refund_payment_entry(
	order_id: str,
	amount: float | None = None,
	*,
	expected_version: str | None = None,
	credit_note: str | None = None,
	at_the_counter: dict | None = None,  # see make_refund_payment_entry
) -> str:
	"""The refund itself. Call make_refund_payment_entry, which holds the lock around this."""
	with latest_committed_reads():
		gateway_requests = upstream.lock_receipt_gateway_requests(order_id)
		frappe.db.get_value("Sales Order", order_id, "name", for_update=True)
	# money that may be this order's is tied first, or the refund could pay it twice.
	refunds.require_no_loose_money(frappe.get_doc("Sales Order", order_id))
	# what a provider already gave back comes first: it is written down, never sent again.
	from commera.orders.sent_refunds import get_sent_refund, is_known, require_its_amount, write_down

	if is_known(sent := get_sent_refund(order_id, for_update=True)):
		return write_down(order_id, sent, amount, expected_version)
	if sent and not sent.name:
		expected_version = require_its_amount(order_id, sent, amount, expected_version)
	elif sent:  # the plan would give the same return back by the order's other payment, or not say why nothing is left
		frappe.throw(sent.doubt)
	# a page that did not see a part come back asks for all the money: refused, it reads the order again.
	from commera.orders.refund_offer import require_same_offer

	expected_version = require_same_offer(order_id, expected_version)
	capture, refund_amount = upstream.get_refund_plan(
		order_id, amount, gateway_requests=gateway_requests, expected_version=expected_version
	)
	# on an invoiced order the money goes back against a credit note (commera/refunds.py): a full
	# refund makes it, a part of the money needs the merchant's. The provider is asked before anything is written,
	# and only once what it would pay is known to be bookable.
	full = is_full_refund(order_id, refund_amount, capture, gateway_requests)
	if refunds.get_invoices(order_id):
		with system_user_session():
			# the money set on the invoices, and failed payouts cancelled, before the credit is required.
			refunds.set_money_against_invoices(order_id)
			# A payout the provider failed holds its credit note paid: it is cancelled first, as submitting the
			# refund would, so that the note owes its money again.
			upstream.cancel_failed_refund_entries(capture, gateway_requests[2])
			refunds.require_credit(order_id, refund_amount, full)
			# A few cents of rounding stay with the order: the provider gets what gets booked.
			refund_amount = min(refund_amount, refunds.get_credit_to_give(order_id, full))
	# the provider is asked before anything is written, and once what it would pay is known to be bookable.
	provider_refund = refunds.ask_the_provider(order_id, capture, refund_amount, credit_note=credit_note)
	# A refund the provider has not confirmed is booked once it is: the money may still not leave.
	if provider_refund and provider_refund.status != "Processed":
		frappe.throw(refunds.not_confirmed_yet())
	# the payout carries the full-refund flag and the locked gateway requests.
	return upstream.submit_refund_payment_entry(
		order_id,
		capture,
		refund_amount,
		provider_refund=provider_refund,
		full=full,
		gateway_requests=gateway_requests[2],
		credit_note=credit_note,  # the credit note paid first
		at_the_counter=at_the_counter,
	)


# All the money the order was to bring in goes back. The status counts in the order's currency and
# the plan in the receipt's: both are brought to the receipt's, which is the books'.
def is_full_refund(order_id: str, amount: float, capture, gateway_requests=None) -> bool:
	with latest_committed_reads():
		status = upstream.get_refund_status(order_id, gateway_requests=gateway_requests)
	order = frappe.get_doc("Sales Order", order_id)
	conversion = flt(status["receipt_conversion"]) or get_books_rate(
		order, capture.paid_from_account_currency
	)
	# the full-refund test counts in the receipt's currency, which is the books'.
	to_bring_in = (get_charge_amount(order) - early_discount.read_order_discount(order_id)) * conversion
	refundable = flt(status["refundable_amount"]) * conversion
	refunded = flt(status["amount_refunded"]) * conversion
	return flt(refundable - amount, 2) <= 0 and flt(to_bring_in - refunded - amount, 2) <= refunds.TOLERANCE


# The books hold a foreign order in their own currency: money is compared in that one.
def get_books_rate(order, books_currency: str) -> float:
	return 1.0 if books_currency == order.currency else flt(order.conversion_rate)
