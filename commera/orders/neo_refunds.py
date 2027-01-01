# //// Neoffice — added file (no upstream equivalent)
"""The money of a cancelled or a credited order: what is given back, by whom, written before the provider is asked."""

from functools import partial

import frappe
from frappe import _
from frappe.utils import flt

from commera import refunds
from commera.checkout.charges import get_charge_amount
from commera.commera_loyalty.orders import (
	get_part_by_card,
	get_part_left_on_card,
	give_card_back,
)
from commera.commera_payment_gateways.lost_refunds import look_up_for_order
from commera.discounts.neo_usage import release_discount_uses
from commera.order_notice import get_money_to_send
from commera.orders import early_discount, shared_receipts, till
from commera.orders import refunds as upstream
from commera.orders.payments import (
	REFUND_ORDER_REMARK_PREFIX,
	can_record_payment,
	require_payment_permission,
)
from commera.orders.status import update_sales_order_ecommerce_status
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.sdk import STORE_ORDER_TYPE


# An order is closed by a credit note: it says so, where upstream says it cannot be cancelled while Closed.
# A second cancel would credit the invoice again.
def validate_can_cancel(order_doc):
	if order_doc.docstatus <= 1 and (
		order_doc.status == "Closed" or order_doc.custom_ecommerce_status == "Cancelled"
	):
		frappe.throw(_("Order already closed!"))
	upstream.validate_can_cancel(order_doc, check_owner=not order_doc.flags.by_staff)


def cancel_held_order(order_id: str, by_staff: bool = False, expected_version: str | None = None) -> float:
	"""upstream's cancel_order, under the order's lock. Returns what it wrote as paid back though nobody has
	sent it, in the order's currency: the shop is told of it (order_notice.py)."""
	with latest_committed_reads():
		gateway_requests = upstream.lock_receipt_gateway_requests(order_id)
		quotations = frappe.db.get_values(
			"Sales Order Item", {"parent": order_id}, "prevdoc_docname", pluck=True
		)
		if names := sorted({name for name in quotations if name}):
			frappe.db.get_values("Quotation", {"name": ["in", names]}, "name", for_update=True)
		order_doc = frappe.get_doc("Sales Order", order_id, for_update=True)
		order_doc.flags.by_staff = by_staff
		validate_can_cancel(order_doc)
		# money that may be this order's is tied first, or the cancel could leave it unpaid.
		refunds.require_no_loose_money(order_doc)
		# upstream refuses an invoice shared with another order, which it would cancel. Here a credit note takes back
		# each order's own share of it (refunds.get_order_shares): no refusal, and no lock on its items.
		invoiced = bool(refunds.get_invoices(order_id))

	cancelling = False
	try:
		# the money that came in goes back. Upstream plans it for every order but cash on delivery,
		# and a prepaid order nobody paid yet is refused there: it is cancelled here with nothing to give back.
		money = plan_the_money_back(order_id, gateway_requests, expected_version)

		# who may give an order's money back: a desk order's money and books are not its author's
		# to give back, and staff who write orders could give theirs the shop's type.
		desk = by_staff or order_doc.order_type != STORE_ORDER_TYPE
		desk = desk or frappe.has_permission("Sales Order", "create")
		# what a provider gave back and the books do not show: written down once the order is undone.
		sent = read_what_to_write(order_id, desk)
		if (money or sent or invoiced) and desk:
			require_payment_permission(order_id)

		if invoiced:
			# undone by a credit note, never by cancelling its invoice: both stay and the order is closed (commera/refunds.py).
			# What the credit notes can no longer take back whole refuses the cancel before anything moves.
			with system_user_session():
				# the money on the invoices is set before the credit notes are counted (commera/refunds.py).
				refunds.set_money_against_invoices(order_id)
				refunds.require_whole_credit(order_id)
				if money:
					# A payout the provider failed holds its credit note paid: it is cancelled first, as it
					# would be by the refund itself, so that the note owes its money again.
					upstream.cancel_failed_refund_entries(money[0], gateway_requests[2])
			# what a provider already sent takes its part of the credit notes.
			money = limit_to_credit(order_id, money, already_sent=sent)
			order_doc.flags.cancellation_refund = get_money_to_send(order_id)  # the buyer's e-mail names it
			cancelling = True
			# An app that refuses a cancellation is asked before any money moves.
			order_doc.run_method("before_cancel")
			# the order is undone by a credit note: provider asked first, note, payout, order closed (cancel_by_credit_note).
			cancel_by_credit_note(order_doc, money, gateway_requests)
			return 0.0

		# a transfer that paid several orders loses this order's part with the cancel: it is counted before, and written as
		# given back after, whatever else gives money back (shared_receipts.py).
		parts = shared_receipts.read_parts(order_id)
		# the buyer's e-mail names it: counted before the cancel takes the payments off the order.
		order_doc.flags.cancellation_refund = get_money_to_send(order_id)
		if desk and shared_receipts.is_owed(parts):
			require_payment_permission(order_id)
		shared_receipts.require_writable(order_id, parts, partial(refuse_to_cancel, order_id, desk))

		provider_refund = waiting = None
		if money:
			# the provider is asked before the order is cancelled: a refusal leaves it as it was.
			provider_refund, order_doc, gateway_requests = ask_the_provider_for_a_cancel(order_doc, money)
			# Its call takes seconds: the accountant may have written a payment meanwhile.
			waiting = money if provider_refund and provider_refund.status != "Processed" else None
			parts = shared_receipts.read_parts(order_id, waiting)

		order_doc.flags.ignore_permissions = True
		cancelling = True
		# Ownership is checked above. ERPNext's get_item_details checks Item permission directly on
		# submit, which a shopper lacks and ignore_permissions does not reach.
		with system_user_session():
			refunds.note_freed_money(order_id)  # what the cancel detaches stays this order's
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

		# what a provider gave back is booked as paid out at once. Money nobody has sent back (a transfer, cash) stays this
		# order's, for the merchant to give back once it is sent: unless the cancel took it out of its reach (parts).
		written_unsent = 0.0
		if provider_refund or (money and not parts and not keeps_its_money(order_id, money)):
			# the payout carries the locked gateway requests, so a failed one is cancelled first.
			upstream.submit_refund_payment_entry(
				order_id,
				*money,
				provider_refund=provider_refund,
				gateway_requests=gateway_requests[2],
				cancelling=True,
			)
			if not provider_refund:
				rate = get_books_rate(order_doc, money[0].paid_from_account_currency)
				written_unsent = flt(money[1] / rate, 2)
		if sent:  # before the parts: a payment out of the same amount would read as this one
			write_down_sent_refunds(order_id)
		written_unsent += shared_receipts.write_parts(order_id, parts)
		shared_receipts.note_what_was_freed(order_id, parts, waiting)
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


# What the page read of an order nobody had paid: its cancel is refused when the money came meanwhile.
NOTHING_PAID = "nothing-paid"


# What a cancel gives back: the whole of the order's money, or nothing when nobody has paid it.
def plan_the_money_back(order_id: str, gateway_requests, expected_version: str | None = None) -> tuple | None:
	if expected_version == NOTHING_PAID:
		if upstream.get_order_payments(order_id, for_update=True):
			frappe.throw(_("This refund has changed. Review the latest balance and try again."))
		expected_version = None
	with latest_committed_reads():
		status = upstream.get_refund_status(order_id, for_update=True, gateway_requests=gateway_requests)
	# money no provider can give back (a transfer, cash) is not a reason to refuse: it stays the order's.
	if not (status["pending"] or status["can_refund"]):
		# The page that asked for the cancel still read money to give back; one that read none of it left goes on.
		if expected_version and expected_version != status["version"]:
			frappe.throw(_("This refund has changed. Review the latest balance and try again."))
		return None
	from commera.orders.sent_refunds import count_uncounted

	given = {"gateway_requests": gateway_requests, "expected_version": expected_version}
	plan = read_plan(order_id, cancelling=True, **given)
	gone = count_uncounted(order_id, plan[0].reference_no) if plan else 0.0
	if not gone:
		return plan
	left = plan[1] - gone
	if not refunds.get_invoices(order_id):
		# Of a payment that paid several orders, the plan's limit may count it already.
		shared = {part.receipt: part for part in shared_receipts.read_parts(order_id)}
		if part := shared.get(plan[0].name):
			left = flt(part.worth * part.left / part.held, 2)
	return (plan[0], left) if left > refunds.CENT else None


# upstream's plan holds a few columns of the payment: its till and its credit notes are read from the whole entry.
def read_plan(order_id: str, amount: float | None = None, **given) -> tuple | None:
	plan = upstream.get_refund_plan(order_id, amount, **given)
	if not plan:
		return None
	with latest_committed_reads():
		return frappe.get_doc("Payment Entry", plan[0].name, for_update=True), plan[1]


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
		locked.flags.update(order_doc.flags)  # who cancels, and what goes back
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


def is_all_paid_back(order, status: dict, requests: list) -> bool:
	"""Nothing of the order's money is left to give back, and the books say so: upstream closes it then. What a gift card
	paid by journal still pays for its goods: the order stays open until the card has its part back too."""
	status, card_part = leave_the_card_out(order, status)
	if not status["fully_refunded"] or status["pending"] or card_part:
		return False
	if refunds.a_discount_card_pays_goods(order):
		return False
	# A refund made on the provider's own page counts as given back before any entry says it: closed now, the order would
	# leave the books without it. The entry that writes the last one down closes it.
	if any(refunds.get_unbooked_refunds(row.name, for_update=True) for row in requests):
		return False
	# An early payer never paid the discount, and one cent of the books can be more than one of a weak currency.
	paid = get_charge_amount(order) - early_discount.read_order_discount(order.name) - get_part_by_card(order)
	missing = flt(paid - status["amount_refunded"], 4)
	return missing <= 0.01 or flt(missing * (flt(order.conversion_rate) or 1), 2) <= refunds.TOLERANCE


def leave_the_card_out(order, status: dict) -> tuple[dict, float]:
	"""`status` of the money alone, without the part a gift card paid by journal (commera_loyalty/orders.py), and what
	of that part a cancel still gives back to the card."""
	part = get_part_by_card(order)
	if not part:
		return dict(status), 0.0
	held = status["remaining_captured"]
	left = flt(max(held - part, 0), 2)
	on_card = get_part_left_on_card(order)
	# All the money is back and the card's part alone is left: the order may still ship for it, or be cancelled. An order
	# the card paid alone is over once its credit notes gave the card everything: no payment ever says it.
	back = (
		held > refunds.CENT >= left
		and not status["can_refund"]
		and (not on_card or bool(upstream.get_order_payments(order.name)))
	)
	status = {**status, "remaining_captured": left, "fully_refunded": status["fully_refunded"] or back}
	return status, on_card


def can_undo_its_invoices(order) -> bool:
	"""Who may write its credit notes, and whether they can take what a gift card still pays."""
	if not refunds.get_invoices(order.name):
		return True
	if not can_record_payment(order.name):
		return False
	return not get_part_left_on_card(order) or can_credit_the_rest(order.name)


def can_credit_the_rest(order_id: str) -> bool:
	"""A cancel of an invoiced order credits what is left of it: offered only when the credit notes can take it."""
	with system_user_session():
		return not refunds.find_what_no_note_takes(order_id, refunds.get_rest_notes(order_id))


def give_back_what_it_took(order_doc):
	"""An order closed for it is paid back whole: closed, not cancelled, so no hook of a cancel runs. Each of the three
	gives back once, whatever comes after."""
	if not refunds.get_invoices(order_doc.name):  # an invoiced one gave its card back with its credit notes
		give_card_back(order_doc)
	refunds.void_payment_requests(order_doc.name)
	release_discount_uses(order_doc)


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
			order_id,
			*money,
			provider_refund=provider_refund,
			gateway_requests=gateway_requests[2],
			cancelling=True,
		)
	write_down_sent_refunds(order_id)  # see read_what_to_write
	with system_user_session():
		# the order's Payment Requests are voided once its money is settled.
		refunds.void_payment_requests(order_id)
		refunds.close_order(order_doc)
		# The order is closed, not cancelled: no hook gives its discount codes back.
		release_discount_uses(order_doc)
	update_sales_order_ecommerce_status(order_id)


def refund_paid_order(
	order_id: str,
	amount: float | None,
	expected_version: str | None,
	credit_note: str | None,
	at_the_counter: dict | None,
	by_a_card: bool = False,
) -> dict:
	"""upstream's refund_order, with its answer, for the money that came in by a provider or by hand."""
	if by_a_card:  # a card of upstream's engine, which is off: never paid out as money instead
		frappe.throw(_("This order cannot be refunded."))
	# The lock a cancel and a shipment take too, held until the books are committed.
	with refunds.order_money_lock(order_id):
		look_up_for_order(order_id)  # a refund never answered holds its amount
		entry = build_refund_payment_entry(
			order_id,
			amount,
			expected_version=expected_version,
			credit_note=credit_note,
			at_the_counter=at_the_counter,
		)
	fields = ["paid_amount", "paid_from_account_currency"]
	paid, currency = frappe.db.get_value("Payment Entry", entry, fields)
	order = frappe.db.get_value("Sales Order", order_id, ["currency", "conversion_rate"], as_dict=True)
	worth = flt(paid) / (get_books_rate(order, currency) or 1)
	return {
		"payment_entry": entry,
		"payment_entries": [entry],
		"gateway_payment_entry": entry,
		"gift_card_refunds": [],
		"issued_gift_card": None,
		"credit_note": credit_note,
		"disabled_purchased_cards": [],
		"total_refunded": flt(worth, upstream.get_refund_precision(order.currency)),
	}


# `expected_version`: the balance the merchant read, checked under the locks as upstream does.
def build_refund_payment_entry(
	order_id: str,
	amount: float | None = None,
	*,
	expected_version: str | None = None,
	credit_note: str | None = None,
	at_the_counter: dict | None = None,  # the till's session the money leaves (orders/till.py)
) -> str:
	"""The refund itself. Call upstream's refund_order, which holds the lock around this (refund_paid_order)."""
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
	capture, refund_amount = read_plan(
		order_id, amount, gateway_requests=gateway_requests, expected_version=expected_version
	)
	# on an invoiced order the money goes back against a credit note (commera/refunds.py): a full refund makes it,
	# a part of the money needs the merchant's.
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


# Money given back by hand at the counter leaves an open drawer: what makes that till count the payment.
def take_from_the_till(order_id: str, capture, at_the_counter: dict | None) -> dict:
	fields = ["company", "currency", "custom_is_store_pickup"]
	order = frappe.db.get_value("Sales Order", order_id, fields, as_dict=True)
	return till.give_back(order, capture, capture.mode_of_payment, **(at_the_counter or {}))


# The payment out of an invoiced order as ERPNext books it, `credit_note` paid first.
def pay_its_credit_notes(order_id: str, capture, amount: float, full: bool, credit_note: str | None):
	if full:
		refunds.credit_the_rest(order_id)
	entry = refunds.pay_credit_notes(order_id, capture, amount, credit_note)
	if not entry:  # it says what the merchant must do first
		refunds.throw_credit_note_needed(order_id)
	# ERPNext words an entry itself unless told not to: this wording is how a payout finds its order.
	entry.custom_remarks = 1
	entry.remarks = f"{REFUND_ORDER_REMARK_PREFIX}{order_id}"
	return entry


# What a cancelled or closed order offers: on an invoice shared with another one, a part of the money received is that
# other order's, and the credit notes alone tell it. The screens, the desk and the refund read this one number.
def limit_to_the_notes(order, amount: float, tenders: list[dict], precision: int) -> float:
	if not (refunds.get_invoices(order.name) and (order.status == "Closed" or refunds.is_cancelled(order))):
		return amount
	with system_user_session():
		owed = refunds.get_credit_to_give(order.name)
	# The notes count in the books' currency, the status in the order's.
	amount = flt(min(amount, owed / (flt(tenders[0]["conversion"]) or 1)), precision)
	return amount if amount > refunds.CENT else 0.0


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
