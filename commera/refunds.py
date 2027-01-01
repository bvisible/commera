# //// Neoffice — added file (no upstream equivalent). Money given back the ERP's way: the provider first, then a
# //// credit note for what is undone, then the Payment Entry that pays it. An invoice is never cancelled.
"""Refunds and cancellations of paid or invoiced orders.

Callers authorize access first and run the writing calls inside system_user_session().
"""

from contextlib import contextmanager
from functools import partial

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.accounts.party import get_party_account
from filelock import FileLock, Timeout
from frappe import _
from frappe.query_builder.functions import Sum  # //// Neoffice
from frappe.utils import cint, cstr, flt, fmt_money, get_site_path, nowdate, sha256_hash

from commera.commera_b2b.customizations import FREED_AMOUNT_FIELD, SALES_ORDER_FIELD
from commera.commera_loyalty import ledger  # //// Neoffice
from commera.commera_loyalty.cart import CARD  # //// Neoffice
from commera.commera_loyalty.orders import (
	get_card_accounts,
	get_card_receipts,
	get_part_given_back,
	give_card_back_against,
	is_paid_by_a_discount_card,
)
from commera.commera_loyalty.sales import (  # //// Neoffice
	hold_cards,
	mint_for,
	refuse_used_cards,
	release_cards,
)
from commera.commera_payment_gateways import lost_refunds
from commera.commera_swiss_payments.bridge import send_to_the_shop
from commera.events.catalog_events import on_sales_order_stock_reservation
from commera.events.order_events import on_sales_order_cancel
from commera.orders import early_discount
from commera.orders.reconciled import take_off_reconciled  # //// Neoffice
from commera.orders.returned_delivery import restore_delivery_rows
from commera.platform.compat import make_sales_return
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.shop_notices import in_team_language
from commera.storefront.cache import bump_stock

# Cash rounding leaves a few cents between a note's totals and its balance.
TOLERANCE = 0.05
CENT = 0.005
SETTING_AGAINST = "commera_sets_a_note_against"  # frappe.flags, see leave_the_credit_limit
SHIPPING_WAIT = 10


def is_held(order_id: str) -> bool:
	return order_id in (frappe.local.flags.commera_money_locks or {})


def get_lock_path(order_id: str) -> str:
	return get_site_path("locks", f"commera-money-{sha256_hash(str(order_id))[:24]}.lock")


def acquire_order(order_id: str, wait: float = 0) -> bool:
	"""Take the order's money lock for this request; False when it already holds it. A second request is refused:
	a file of its own, so that a cancel can still save the document."""
	if is_held(order_id):
		return False
	lock = FileLock(get_lock_path(order_id))
	try:
		lock.acquire(timeout=wait)
	except Timeout:
		frappe.throw(_("Another operation is running on this order: try again in a moment."))
	held = frappe.local.flags.commera_money_locks or {}
	held[order_id] = lock
	frappe.local.flags.commera_money_locks = held
	return True


def release_order(order_id: str):
	lock = (frappe.local.flags.commera_money_locks or {}).pop(order_id, None)
	if lock:
		lock.release()


def release_after_transaction(order_id: str):
	"""Held until what was written is committed: the next one then reads it."""
	frappe.db.after_commit.add(partial(release_order, order_id))
	frappe.db.after_rollback.add(partial(release_order, order_id))


def hold_order(order_id: str):
	"""One money or shipping gesture at a time on an order, to the end of the transaction. Shipping gestures
	follow one another: a second one waits a moment rather than failing."""
	if acquire_order(order_id, wait=SHIPPING_WAIT):
		release_after_transaction(order_id)


@contextmanager
def order_money_lock(order_id: str, wait: float = 0):
	"""The same hold for a gesture that asks a provider, whose call commits midway: released only at the end."""
	taken = acquire_order(order_id, wait=wait)
	try:
		yield
	except BaseException:
		if taken:
			release_order(order_id)
		raise
	if taken:
		release_after_transaction(order_id)


def is_cancelled(order) -> bool:
	"""Cancelled for the shop: the document is, or a credit note undid it and ERPNext closed the order."""
	return cint(order.get("docstatus")) == 2 or order.get("custom_ecommerce_status") == "Cancelled"


def keeps_nothing(order) -> bool:
	"""Cancelled before any invoice: all the money received for it is the customer's, whatever the order was worth."""
	return order.docstatus == 2 and not get_invoices(order.name)


def get_order_documents(order_id: str) -> list[str]:
	"""The submitted invoices and credit notes that name the order."""
	filters = {"sales_order": order_id, "docstatus": 1}
	return frappe.get_all("Sales Invoice Item", filters=filters, pluck="parent", distinct=True)


def get_invoices(order_id: str) -> list[str]:
	"""The order's invoices, credit notes left out."""
	names = get_order_documents(order_id)
	return frappe.get_all(
		"Sales Invoice",
		filters={"name": ["in", names or [""]], "is_return": 0},
		pluck="name",
		order_by="creation asc",
	)


def get_order_shares(order_id: str) -> dict[str, float]:
	"""{document: the part of it that is this order's}. An invoice written by hand can bill several orders."""
	shares = {order_id: 1.0}
	names = get_order_documents(order_id)
	rows = frappe.get_all(
		"Sales Invoice Item",
		filters={"parent": ["in", names or [""]]},
		fields=["parent", "sales_order", "base_net_amount"],
	)
	for name in names:
		lines = [row for row in rows if row.parent == name]
		if all(row.sales_order in (order_id, None, "") for row in lines):
			shares[name] = 1.0
			continue
		total = sum(abs(flt(row.base_net_amount)) for row in lines)
		own = sum(abs(flt(row.base_net_amount)) for row in lines if row.sales_order == order_id)
		shares[name] = own / total if total else 0.0
	return shares


def get_entry_references(entries: list) -> dict[str, list]:
	rows = frappe.get_all(
		"Payment Entry Reference",
		filters={"parent": ["in", list(entries) or [""]], "docstatus": 1},
		fields=["parent", "reference_name", "allocated_amount"],
	)
	references = {}
	for row in rows:
		references.setdefault(row.parent, []).append(row)
	return references


def get_order_amount(paid_amount: float, references: list, shares: dict) -> float:
	"""The part of one payment that is the order's: all of it when it names nothing else."""
	if all(shares.get(row.reference_name) == 1 for row in references):
		return flt(paid_amount)
	return sum(abs(flt(row.allocated_amount)) * shares.get(row.reference_name, 0) for row in references)


def get_received_amount(order_id: str, captures: list, worth: float) -> float:
	"""What came in for this order: a single transfer can pay several, so only what is set against the order's
	own documents counts (ERPNext detaches a cancelled order's line). A payment booked for this order alone
	stays its money once detached, up to what the order is worth."""
	shares = get_order_shares(order_id)
	references = get_entry_references([row.name for row in captures])
	rows = (row for capture in captures for row in references.get(capture.name, []))
	set_against = sum(abs(flt(row.allocated_amount)) * shares.get(row.reference_name, 0) for row in rows)
	apart = sum(flt(row.unallocated_amount) for row in captures if row.get(SALES_ORDER_FIELD) == order_id)
	return flt(set_against + min(apart, max(0, worth - set_against)), 2)


def get_account_total(invoice) -> float:
	"""An invoice's total in the currency its customer account is kept in, as its outstanding is."""
	if invoice.party_account_currency != invoice.currency:
		return flt(invoice.base_rounded_total or invoice.base_grand_total)
	return flt(invoice.rounded_total or invoice.grand_total)


def get_open_credit_notes(order_id: str) -> list:
	"""The credit notes that still owe the customer money on this order, oldest first; `open` is that amount."""
	shares = get_order_shares(order_id)
	notes = frappe.get_all(
		"Sales Invoice",
		filters={
			"name": ["in", get_order_documents(order_id) or [""]],
			"is_return": 1,
			"outstanding_amount": ["<", 0],
		},
		fields=[
			"name",
			"grand_total",
			"rounded_total",
			"base_grand_total",
			"base_rounded_total",
			"currency",
			"party_account_currency",
			"outstanding_amount",
			"return_against",
		],
		order_by="creation asc",
	)
	for note in notes:
		billed = -get_account_total(note) * shares.get(note.name, 0)
		note.open = flt(min(-flt(note.outstanding_amount), billed), 2)
	return [note for note in notes if note.open > 0]


def get_refunded_amount(order_id: str, captures: list) -> float:
	"""Money already given back for this order: the payments out that carry a capture's reference and name no
	document nor another order, and those that pay this order's invoices and credit notes."""
	capture = captures[0]
	filters = {
		"payment_type": "Pay",
		"docstatus": 1,
		"party_type": capture.party_type,
		"party": capture.party,
		"company": capture.company,
	}
	references = [row.reference_no for row in captures if row.reference_no]
	by_reference = frappe.get_all(
		"Payment Entry",
		filters={**filters, "reference_no": ["in", references or [""]]},
		pluck="name",
	)
	shares = get_order_shares(order_id)
	naming = frappe.get_all(
		"Payment Entry Reference",
		filters={"reference_name": ["in", list(shares)], "docstatus": 1},
		pluck="parent",
	)
	# And those booked for it, whatever an amendment since left them naming.
	booked = frappe.get_all("Payment Entry", filters={**filters, SALES_ORDER_FIELD: order_id}, pluck="name")
	entries = frappe.get_all(
		"Payment Entry",
		filters={**filters, "name": ["in", [*by_reference, *naming, *booked] or [""]]},
		fields=["name", "paid_amount", SALES_ORDER_FIELD],
	)
	named = get_entry_references([row.name for row in entries])
	# One that names no document is the order's it was booked for, not every order's of the same transfer.
	amounts = (
		get_order_amount(row.paid_amount, named.get(row.name, []), shares)
		for row in entries
		if named.get(row.name) or row[SALES_ORDER_FIELD] in (None, "", order_id)
	)
	return flt(sum(amounts), 2)


def get_desk_refunds(order, entries: list, counted) -> dict[str, float]:
	"""{payment out: what it gave back for this order, in the order's currency} for the payments the provider's refund
	engine does not read. A refund made at the desk carries the bank's own reference, not the capture's: it is found
	by the invoices and credit notes it pays, or by the order it was booked for. `counted` are the ones already read."""
	# A gift card's journal names no party.
	capture = next((entry for entry in entries if entry["party"]), entries[0])
	filters = {
		"payment_type": "Pay",
		"docstatus": 1,
		"party_type": capture["party_type"],
		"party": capture["party"],
		"company": capture["company"],
	}
	shares = get_order_shares(order.name)
	naming = frappe.get_all(
		"Payment Entry Reference",
		filters={"reference_name": ["in", list(shares)], "docstatus": 1},
		pluck="parent",
	)
	booked = frappe.get_all("Payment Entry", filters={**filters, SALES_ORDER_FIELD: order.name}, pluck="name")
	rows = frappe.get_all(
		"Payment Entry",
		filters={**filters, "name": ["in", sorted({*naming, *booked} - set(counted)) or [""]]},
		fields=["name", "paid_amount", "base_paid_amount", "paid_from_account_currency", SALES_ORDER_FIELD],
	)
	named = get_entry_references([row.name for row in rows])
	rate = flt(order.conversion_rate) or 1
	refunded = {}
	for row in rows:
		# One that names no document is the order's it was booked for, not every order's of the same transfer.
		if not (named.get(row.name) or row[SALES_ORDER_FIELD] in (None, "", order.name)):
			continue
		amount = get_order_amount(row.paid_amount, named.get(row.name, []), shares)
		if row.paid_from_account_currency != order.currency and flt(row.paid_amount):
			amount = flt(row.base_paid_amount) * amount / flt(row.paid_amount) / rate
		refunded[row.name] = flt(amount)
	return refunded


def get_what_was_freed(payout: str, amount: float) -> float:
	"""What the order received with the payment that its cancel freed and this payout gives back (orders/shared_receipts.py):
	its other payments do not hold it. In the currency of `amount`, what the payout gave back."""
	entry = frappe.db.get_value(
		"Payment Entry", payout, ["received_amount", FREED_AMOUNT_FIELD], as_dict=True
	)
	return amount * flt(entry.get(FREED_AMOUNT_FIELD)) / flt(entry.received_amount)


def get_provider_rate(currency: str, request_amount: float, capture) -> float:
	"""Units of the provider's currency for one of the books': the books hold a foreign order in their own."""
	if currency == capture.paid_from_account_currency:
		return 1.0
	paid = frappe.get_all(
		"Payment Entry",
		filters={"reference_no": capture.reference_no, "payment_type": "Receive", "docstatus": 1},
		pluck="paid_amount",
	)
	return flt(request_amount) / sum(flt(amount) for amount in paid)


def watch_unbooked(refund: str, order_id: str):
	"""Should the books fail after the provider's yes, the shop hears that money left and is not booked."""
	report = partial(
		frappe.enqueue,
		"commera.refunds.report_unbooked",
		refund=refund,
		order_id=order_id,
		enqueue_after_commit=False,
	)
	frappe.db.after_rollback.add(report)


def not_confirmed_yet() -> str:
	return _(
		"The provider has taken the refund but not confirmed it yet: nothing is booked. Use Refund for the same"
		" amount once it confirms."
	)


def never_answered(amount: str, gateway: str, refund: str) -> str:
	return _(
		"{0} was asked back from {1}, which gave no clear answer. Check there whether the money left, then say it on"
		" the Gateway Refund {2}."
	).format(amount, gateway, refund)


def refund_exactly(amount: float) -> str:
	return _(
		"{0} was already sent back at the provider and is not booked: refund exactly that amount to book it."
	).format(amount)


def ask_the_provider(
	order_id: str,
	capture,
	amount: float,
	whole: bool = False,
	credit_note: str | None = None,
	besides: bool = False,
):
	"""The money goes back at the provider before the ERP writes anything, so a refusal leaves no trace in the
	books. Its answer is committed at once. Returns the Gateway Refund to tie to the Payment Entry (book it only
	when its status is Processed), or None when no provider holds this money.

	`whole`: every card the order bought goes back with it, off from before the provider is asked until the credit
	note takes them. `credit_note`: what it pays. `besides`: on top of what already went back, which the caller books."""
	if not capture.reference_no:
		return None
	filters = {"order_ref": capture.reference_no, "gateway": capture.mode_of_payment}
	fields = ["name", "currency_code", "amount", "status", "gateway", "order_ref"]
	request = frappe.db.get_value("Gateway Payment Request", filters, fields, as_dict=True)
	if not request:
		return None
	rate = get_provider_rate(request.currency_code, request.amount, capture)

	# A refund the provider took that the books do not show (made there, a failure after its yes, or its entry
	# cancelled since). One never answered has no provider id: the money may have left, nothing more is asked.
	lost_refunds.look_up(request.name, quiet=True)
	unbooked = get_unbooked_refunds(request.name, for_update=True)
	refuse_an_unanswered_one(order_id, unbooked, rate, capture)
	if besides:  # what another order paid by the same payment asked for is not this one's
		unbooked = [row for row in unbooked if row.status != "Processed" and is_meant_for(row, order_id)]
	if unbooked:
		match = next((row for row in unbooked if flt(row.amount, 2) == flt(amount * rate, 2)), None)
		if not match:
			frappe.throw(refund_exactly(flt(unbooked[0].amount / rate, 2)))
		if whole:
			release_cards(order_id)  # for the credit note, in the same transaction
		return frappe.get_doc("Gateway Refund", match.name)

	# //// Neoffice — a request that has not taken the money (still pending, expired) holds none to give back, and
	# the engine refuses to refund it: the payment came in by another way. refund_for_entry reads it the same way.
	if request.status not in ("Paid", "Partially Refunded"):
		return None

	if order_id:
		from commera.orders.sent_refunds import require_not_written

		require_not_written(order_id, request)
	if whole:
		hold_cards(order_id)
	try:
		refund = frappe.get_doc("Gateway Payment Request", request.name).create_refund(
			flt(amount * rate, 2), reference=credit_note or order_id
		)
	except Exception:
		# The engine committed its refusal, the cards off with it: they are on again once this request is undone.
		if whole:
			release = partial(release_refused_cards_later, order_id, request.name, enqueue_after_commit=False)
			frappe.db.after_rollback.add(release)
		refuse_an_unanswered_one(order_id, get_unbooked_refunds(request.name), rate, capture)
		raise
	if refund.status == "Failed":
		if whole:
			release_cards(order_id)
		# Nothing else is written yet: the refusal is kept, or its amount stays held.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		frappe.throw(_("The payment provider refused the refund: nothing was booked."))
	# The money is on its way: the provider's answer is kept whatever the books do next.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	if refund.status == "Processed":
		watch_unbooked(refund.name, order_id)
	if whole:
		release_cards(
			order_id
		)  # not committed: the credit note takes them, and whatever undoes it leaves them off
	return refund


def get_meant_orders(reference: str | None) -> list[str]:
	"""The order a refund was asked for, or those its credit note takes back. None when the shop did not ask for it."""
	if not reference:
		return []
	if frappe.db.exists("Sales Order", reference):
		return [reference]
	filters = {"parent": reference, "sales_order": ["is", "set"]}
	return frappe.get_all("Sales Invoice Item", filters, pluck="sales_order", distinct=True)


def is_meant_for(refund, order_id: str) -> bool:
	orders = get_meant_orders(refund.reference)
	return not orders or order_id in orders


def refuse_an_unanswered_one(order_id: str | None, unbooked: list, rate: float, capture):
	from commera.orders.payments import can_record_payment

	lost = next((row for row in unbooked if row.status == "Pending" and not row.refund_id), None)
	if lost and order_id and not can_record_payment(order_id):  # a shopper who cancels
		frappe.throw(_("Contact the store to cancel this order and arrange a manual refund."))
	if lost:
		amount = fmt_money(flt(lost.amount / rate, 2), currency=capture.paid_from_account_currency)
		frappe.throw(never_answered(amount, capture.mode_of_payment, lost.name))


def release_refused_cards_later(order_id: str, request: str, enqueue_after_commit: bool = True):
	frappe.enqueue(
		"commera.refunds.release_refused_cards",
		order_id=order_id,
		request=request,
		enqueue_after_commit=enqueue_after_commit,
	)


def release_refused_cards(order_id: str, request: str):
	"""The provider refused: the cards are on again, unless it was asked once more since. One payment can pay several
	orders of one invoice."""
	from commera.commera_payment_gateways.payment_entry import read_order_gateway_requests

	if acquire_order(order_id, wait=60):
		release_after_transaction(order_id)
	if get_unbooked_refunds(request):
		return
	billed = {"parent": ["in", get_invoices(order_id)], "sales_order": ["is", "set"]}
	for name in frappe.get_all("Sales Invoice Item", billed, pluck="sales_order", distinct=True):
		# Another order of the invoice may have its own refund on the way.
		if not any(get_unbooked_refunds(row.name) for row in read_order_gateway_requests(name)):
			release_cards(name)


def refund_for_entry(entry):
	"""A refund written at the desk: the provider is asked before the entry is submitted, in its own currency.
	A refund it already took and the books did not is booked by this entry, never asked twice."""
	if entry.payment_type != "Pay":
		return
	# The order's Refund ties its own before submitting; an amendment takes over the one of the entry it replaces.
	chain = [entry.name]
	while amended_from := frappe.db.get_value("Payment Entry", chain[-1], "amended_from"):
		chain.append(amended_from)
	filters = {"payment_entry": ["in", chain], "status": ["!=", "Failed"]}
	asked = frappe.db.get_value("Gateway Refund", filters, ["name", "payment_entry"], as_dict=True)
	if asked:
		if asked.payment_entry != entry.name:
			keep_the_refunded_amount(entry, asked.payment_entry)
			name_its_order(entry)
			frappe.db.set_value("Gateway Refund", asked.name, "payment_entry", entry.name)
		return
	if not entry.reference_no:
		return

	filters = {"order_ref": entry.reference_no, "gateway": entry.mode_of_payment}
	request = frappe.db.get_value("Gateway Payment Request", filters, ["name", "status"], as_dict=True)
	if not request:
		return
	if request.status not in ("Paid", "Partially Refunded") and not get_unbooked_refunds(
		request.name, for_update=True
	):
		return

	captures = frappe.get_all(
		"Payment Entry",
		# In the entry's own mode of payment: a receipt recorded again under another one hides the provider's.
		filters={
			"reference_no": entry.reference_no,
			"mode_of_payment": entry.mode_of_payment,
			"payment_type": "Receive",
			"docstatus": 1,
		},
		fields=["reference_no", "mode_of_payment", "paid_from_account_currency"],
		order_by="creation asc",
		limit=1,
	)
	capture = (
		captures[0]
		if captures
		else frappe._dict(
			reference_no=entry.reference_no,
			mode_of_payment=entry.mode_of_payment,
			paid_from_account_currency=entry.paid_to_account_currency,
		)
	)
	order_id = get_entry_order(entry) or get_refund_order(request.name)
	with order_money_lock(order_id or request.name):
		refund = ask_the_provider(order_id, capture, flt(entry.paid_amount))
		if refund is None:  # //// Neoffice — ask_the_provider found no money at the provider to give back
			return
		if refund.status != "Processed":
			frappe.throw(not_confirmed_yet())
		refund.db_set("payment_entry", entry.name)
	name_its_order(entry)


def name_its_order(entry):
	"""Without it the engine shares it between every order the payment it gives back had paid. An amendment copies the
	remark of the one it replaces, which may have been for another order."""
	from commera.orders.payments import REFUND_ORDER_REMARK_PREFIX

	orders = get_paid_orders(entry)
	copied = cstr(entry.remarks).startswith(REFUND_ORDER_REMARK_PREFIX)
	if len(orders) == 1 and (copied or not entry.custom_remarks):
		entry.custom_remarks, entry.remarks = 1, f"{REFUND_ORDER_REMARK_PREFIX}{orders.pop()}"


def get_unbooked_refunds(payment_request: str, for_update: bool = False) -> list:
	"""The refunds the provider may have paid that no submitted entry shows: none booked yet, or the entry that
	booked one was cancelled."""
	fields = ["name", "amount", "refund_id", "payment_entry", "status", "reference", "creation"]
	# Upstream's ledger before Gateway Refund: the request itself names the payments of the refunds it moved there.
	moved = frappe.db.get_value("Gateway Payment Request", payment_request, "refund_payment_entries")
	with latest_committed_reads():
		sent = frappe.db.get_values(
			"Gateway Refund",
			{"payment_request": payment_request, "status": ["!=", "Failed"]},
			fields,
			as_dict=True,
			order_by="creation asc",
			for_update=for_update,
		)
		sent = [row for row in sent if not is_booked(row.payment_entry, for_update)]
	return [row for row in sent if not moved or row.payment_entry or row.status == "Pending"]


def is_booked(payment_entry: str | None, for_update: bool) -> bool:
	if not payment_entry:
		return False
	return frappe.db.get_value("Payment Entry", payment_entry, "docstatus", for_update=for_update) == 1


def keep_the_refunded_amount(entry, replaced: str):
	paid = flt(frappe.db.get_value("Payment Entry", replaced, "paid_amount"))
	if abs(flt(entry.paid_amount) - paid) > TOLERANCE:
		frappe.throw(
			_("The provider has already sent {0} back: this entry has to keep that amount.").format(
				fmt_money(paid, currency=entry.paid_from_account_currency)
			)
		)


def get_paid_orders(entry) -> set[str]:
	"""The orders a payment names, by themselves or by their invoices and credit notes."""
	orders = {row.reference_name for row in entry.references if row.reference_doctype == "Sales Order"}
	invoices = [row.reference_name for row in entry.references if row.reference_doctype == "Sales Invoice"]
	if invoices:
		billed = {"parent": ["in", invoices], "sales_order": ["is", "set"]}
		orders.update(frappe.get_all("Sales Invoice Item", filters=billed, pluck="sales_order"))
	return orders


def get_entry_order(entry) -> str | None:
	"""The one order a refund written by hand is for. The payment it gives back can have paid several."""
	orders = get_paid_orders(entry)
	return orders.pop() if len(orders) == 1 else entry.get(SALES_ORDER_FIELD)


def note_sales_order(entry):
	"""A payment or a refund keeps the order it was for: amending an invoice or a credit note detaches it."""
	if entry.party_type != "Customer":
		return
	orders = get_paid_orders(entry)
	if len(orders) == 1:
		entry.set(SALES_ORDER_FIELD, orders.pop())
	# A transfer for several orders is none's; a refund of a shared invoice keeps the order it was asked for.
	elif orders and (entry.payment_type == "Receive" or entry.get(SALES_ORDER_FIELD) not in orders):
		entry.set(SALES_ORDER_FIELD, None)


def require_no_loose_money(order):
	"""Refuse while the customer holds money tied to no order and no invoice, booked since this order: an entry
	from before the order was kept on it, a transfer for several orders or a journal entry ERPNext detached may
	be this order's. Giving back or cancelling then would leave it unpaid, or pay it twice."""
	loose = [*get_loose_payments(order), *get_loose_journals(order)]
	# //// Neoffice — an advance entered by hand through a journal entry is no payment entry: the cancel cannot give it back.
	advances = get_journal_advances(order)
	# What came in counts up and what went back counts down: a payment given back by hand cancels itself out.
	if abs(sum(flt(row.amount) for row in loose)) <= CENT and not advances:
		return
	if not frappe.has_permission("Payment Entry"):
		frappe.throw(_("This order cannot be cancelled online. Please contact the shop."))
	if advances:
		message = _(
			"This order holds an advance entered by journal entry: {0}. Give it back in ERPNext, then try again."
		)
		frappe.throw(message.format(", ".join(row.name for row in advances)))
	message = _(
		"This customer has money tied to no order and no invoice: {0}. Reconcile it in ERPNext, then try again."
	)
	frappe.throw(message.format(", ".join(row.name for row in loose)))


# //// Neoffice — added function: the journal entries that set money against this order, which no cancel gives back.
def get_journal_advances(order) -> list:
	"""Journal entries that set the customer's money against the order, net of one that took it back.

	A gift card's own entries are the card's: cancelling the order gives them back."""
	if get_order_documents(order.name):
		return []
	line = frappe.qb.DocType("Journal Entry Account")
	journal = frappe.qb.DocType("Journal Entry")
	amount = Sum(line.credit_in_account_currency - line.debit_in_account_currency)
	rows = (
		frappe.qb.from_(line)
		.join(journal)
		.on(journal.name == line.parent)
		.select(line.parent.as_("name"), amount.as_("amount"))
		.where(journal.docstatus == 1)
		.where(line.party_type == "Customer")
		.where(line.party == order.customer)
		.where(line.reference_type == "Sales Order")
		.where(line.reference_name == order.name)
		.groupby(line.parent)
	).run(as_dict=True)
	accounts = get_card_accounts()
	if rows and accounts:
		filters = {"parent": ["in", [row.name for row in rows]], "account": ["in", accounts]}
		cards = set(frappe.get_all("Journal Entry Account", filters=filters, pluck="parent"))
		rows = [row for row in rows if row.name not in cards]
	if sum(flt(row.amount) for row in rows) <= CENT:
		return []
	return [row for row in rows if flt(row.amount) > CENT]


def get_loose_payments(order) -> list:
	filters = {
		"party_type": "Customer",
		"party": order.customer,
		"company": order.company,
		"docstatus": 1,
		"payment_type": ["in", ["Receive", "Pay"]],
		"unallocated_amount": [">", 0],
		SALES_ORDER_FIELD: ["is", "not set"],
	}
	# Booked since the order, or detached since then: ERPNext stamps an entry it unlinks.
	since = [["posting_date", ">=", order.transaction_date], ["modified", ">=", order.creation]]
	fields = ["name", "payment_type", "unallocated_amount", FREED_AMOUNT_FIELD]
	rows = frappe.get_all("Payment Entry", filters=filters, or_filters=since, fields=fields)
	for row in rows:
		if row.payment_type == "Pay":
			row.amount = -flt(row.unallocated_amount)
		else:
			row.amount = max(flt(row.unallocated_amount) - flt(row.get(FREED_AMOUNT_FIELD)), 0)
	# //// Neoffice — a payment out keeps its whole amount once reconciled: it was loose for ever, and held every refund.
	return [row for row in take_off_reconciled("Payment Entry", rows) if abs(row.amount) > CENT]


def note_freed_money(order_id: str) -> None:
	"""Before the order's cancel: what an entry of several orders, or of none, holds for this one is about to be
	freed from it, and stays this order's. Kept on the entry, so that it is not taken for another order's."""
	filters = {
		"reference_doctype": "Sales Order",
		"reference_name": order_id,
		"docstatus": 1,
		"allocated_amount": [">", 0],
	}
	for row in frappe.get_all(
		"Payment Entry Reference", filters=filters, fields=["parent", "allocated_amount"]
	):
		fields = [SALES_ORDER_FIELD, FREED_AMOUNT_FIELD]
		entry = frappe.db.get_value("Payment Entry", row.parent, fields, as_dict=True)
		if entry.get(SALES_ORDER_FIELD) != order_id:
			freed = flt(entry.get(FREED_AMOUNT_FIELD)) + flt(row.allocated_amount)
			frappe.db.set_value("Payment Entry", row.parent, FREED_AMOUNT_FIELD, freed, update_modified=False)


def get_loose_journals(order) -> list:
	"""Journal entries with a line on the customer that names nothing. A gift card's own entries are the card's."""
	line = frappe.qb.DocType("Journal Entry Account")
	journal = frappe.qb.DocType("Journal Entry")
	amount = Sum(line.credit_in_account_currency - line.debit_in_account_currency)
	rows = (
		frappe.qb.from_(line)
		.join(journal)
		.on(journal.name == line.parent)
		.select(line.parent.as_("name"), amount.as_("amount"))
		.where(journal.docstatus == 1)
		.where(journal.company == order.company)
		.where((journal.posting_date >= order.transaction_date) | (line.modified >= order.creation))
		.where(line.party_type == "Customer")
		.where(line.party == order.customer)
		.where(line.reference_type.isnull() | (line.reference_type == ""))
		.groupby(line.parent)
	).run(as_dict=True)
	rows = [row for row in take_off_reconciled("Journal Entry", rows) if abs(flt(row.amount)) > CENT]
	accounts = get_card_accounts()
	if not (rows and accounts):
		return rows
	filters = {"parent": ["in", [row.name for row in rows]], "account": ["in", accounts]}
	cards = set(frappe.get_all("Journal Entry Account", filters=filters, pluck="parent"))
	return [row for row in rows if row.name not in cards]


def set_money_against_invoices(order_id: str):
	"""The order's money that sits apart from its invoices goes onto the unpaid ones before any is given back: an
	advance still set against the order, or a payment ERPNext detached (an invoice amended, an unreconcile)."""
	filters = {
		"reference_doctype": "Sales Order",
		"reference_name": order_id,
		"docstatus": 1,
		"allocated_amount": [">", 0],
	}
	advances = frappe.get_all("Payment Entry Reference", filters=filters, fields=["name", "parent"])
	booked = {SALES_ORDER_FIELD: order_id, "payment_type": "Receive", "docstatus": 1}
	booked["unallocated_amount"] = [">", 0]
	apart = set(frappe.get_all("Payment Entry", filters=booked, pluck="name"))
	entries = sorted({row.parent for row in advances} | apart)
	if not entries:
		return
	shares = get_order_shares(order_id)
	rows = {row.name for row in advances}
	for name in get_invoices(order_id):
		if flt(frappe.db.get_value("Sales Invoice", name, "outstanding_amount")) <= 0:
			continue
		if shares[name] < 1:
			frappe.throw(
				_(
					"This order holds money paid in advance and an invoice shared with another order: give it"
					" back in ERPNext."
				)
			)
		for entry in entries:
			set_against(name, entry, partial(is_orders_money, entry=entry, rows=rows, apart=apart))


def is_orders_money(row, entry: str, rows: set, apart: set) -> bool:
	if row.reference_type != "Payment Entry" or row.reference_name != entry:
		return False
	return row.reference_row in rows if row.reference_row else entry in apart


def get_rest_notes(order_id: str) -> list:
	"""Unsaved credit notes for everything of the order no earlier one took back, one per invoice."""
	shares = get_order_shares(order_id)
	notes = []
	for invoice_name in get_invoices(order_id):
		note = make_sales_return(invoice_name)
		shared = shares[invoice_name] < 1
		items = [row for row in note.items if flt(row.qty) and (not shared or row.sales_order == order_id)]
		note.set("items", items)
		if not note.items:
			continue
		if shared:
			# A charge of an invoice for several orders is no one order's: the merchant credits it by hand.
			note.set("taxes", [row for row in note.taxes if row.charge_type != "Actual"])
			note.shipping_rule = None  # applied again when the note is saved: it would bill the delivery back
			note.run_method("calculate_taxes_and_totals")
		else:
			restore_delivery_rows(note, frappe.get_doc("Sales Invoice", invoice_name))
			leave_out_credited_charges(note, invoice_name)
		notes.append(note)
	return notes


def leave_out_credited_charges(note, invoice_name: str):
	"""ERPNext puts a whole fixed charge (delivery, cash on delivery) on each credit note: what an earlier one
	already gave back is left out."""
	earlier = frappe.get_all(
		"Sales Invoice", filters={"return_against": invoice_name, "docstatus": 1}, pluck="name"
	)
	if not earlier:
		return
	given = {}
	filters = {"parent": ["in", earlier], "parenttype": "Sales Invoice", "charge_type": "Actual"}
	for row in frappe.get_all(
		"Sales Taxes and Charges", filters=filters, fields=["account_head", "tax_amount"]
	):
		given[row.account_head] = given.get(row.account_head, 0) + flt(row.tax_amount)
	for row in note.taxes:
		if row.charge_type == "Actual" and (credited := given.pop(row.account_head, 0)):
			# Two charges can sit on one account (delivery, cash on delivery): what the first cannot take is the next's.
			given[row.account_head] = min(0, credited - flt(row.tax_amount))
			row.tax_amount = min(0, flt(row.tax_amount) - credited)
	note.run_method("calculate_taxes_and_totals")


def require_whole_credit(order_id: str):
	"""Refuse to cancel what credit notes can no longer take back whole: a price given back on every unit leaves
	no quantity to credit the rest with. Invoices that bill other orders too are not judged."""
	from commera.orders.exchanges import (
		refuse_to_refund_an_exchange,
	)  # it sets credit notes against invoices here

	refuse_to_refund_an_exchange(order_id)
	notes_to_make = get_rest_notes(order_id)
	refuse_used_cards(order_id, notes_to_make)
	if name := find_what_no_note_takes(order_id, notes_to_make):
		frappe.throw(
			_(
				"The credit notes of invoice {0} take back its quantities but not its whole amount: the shop"
				" has to finish the credit before the order can be cancelled."
			).format(name)
		)


def find_what_no_note_takes(order_id: str, notes_to_make: list) -> str | None:
	"""The invoice that stays owed in part once `notes_to_make` are written, where every unit is credited already."""
	shares = get_order_shares(order_id)
	rest = {}
	for note in notes_to_make:
		total = flt(note.rounded_total or note.grand_total)
		rest[note.return_against] = rest.get(note.return_against, 0) - total
	for name in get_invoices(order_id):
		if shares[name] < 1:
			continue
		billed = frappe.db.get_value("Sales Invoice", name, ["rounded_total", "grand_total"], as_dict=True)
		filters = {"return_against": name, "docstatus": 1}
		notes = frappe.get_all("Sales Invoice", filters=filters, fields=["rounded_total", "grand_total"])
		returned = -sum(flt(note.rounded_total or note.grand_total) for note in notes)
		left = flt(billed.rounded_total or billed.grand_total) - returned - rest.get(name, 0)
		if flt(left, 2) > TOLERANCE:
			return name
	return None


def get_credit_to_give(order_id: str, full: bool = True, settled: bool = False) -> float:
	"""What the credit notes owe the customer on this order; with `full`, what the rest of them would add. `settled`: as
	once its own money is on its invoices (set_money_against_invoices), which only the refund itself does."""
	notes = get_open_credit_notes(order_id)
	# What went back already and no note shows any more (amended, unreconciled) is not given twice.
	apart = get_refunded_apart(order_id)
	if not full:
		return flt(max(0, sum(note.open for note in notes) - apart), 2)
	owed = {}
	for note in notes:
		owed[note.return_against] = owed.get(note.return_against, 0) + note.open
	for note in get_rest_notes(order_id):
		currency = frappe.db.get_value("Sales Invoice", note.return_against, "party_account_currency")
		note.party_account_currency = currency
		owed[note.return_against] = owed.get(note.return_against, 0) - get_account_total(note)
	# Settling sets the notes against all their invoice still asks, another order's part included: one customer
	# owes it. Only what is left comes back.
	shares = get_order_shares(order_id) if settled else {}
	available = 0.0
	for invoice, amount in owed.items():
		own = shares.get(invoice) == 1
		outstanding = 0 if own else flt(frappe.db.get_value("Sales Invoice", invoice, "outstanding_amount"))
		available += max(0, amount - max(0, outstanding))
	return flt(max(0, available - apart), 2)


def get_refunded_apart(order_id: str) -> float:
	filters = {SALES_ORDER_FIELD: order_id, "payment_type": "Pay", "docstatus": 1}
	filters["unallocated_amount"] = [">", 0]
	rows = frappe.get_all("Payment Entry", filters=filters, fields=["name", "unallocated_amount"])
	for row in rows:
		row.amount = -flt(row.unallocated_amount)
	# //// Neoffice — one reconciled is off the note, or off the receipt, already: it was taken off a second time.
	return -sum(row.amount for row in take_off_reconciled("Payment Entry", rows))


def require_credit(order_id: str, amount: float, full: bool):
	"""Refuse, before the provider is asked, what no credit note covers. A full refund makes the notes itself; a
	partial one pays the merchant's, with the lines and VAT they chose."""
	from commera.orders.exchanges import (
		refuse_to_refund_an_exchange,
	)  # it sets credit notes against invoices here

	if full:
		refuse_to_refund_an_exchange(order_id)
		refuse_used_cards(order_id, get_rest_notes(order_id))
	if flt(amount - get_credit_to_give(order_id, full), 2) > (TOLERANCE if full else CENT):
		throw_credit_note_needed(order_id)


def throw_credit_note_needed(order_id: str):
	frappe.throw(say_credit_note_needed(order_id))


def say_credit_note_needed(order_id: str) -> str:
	return _(
		"Create the credit note on invoice {0} first, with the lines and VAT to give back: Refund then pays it."
	).format(", ".join(get_invoices(order_id)))


def credit_the_rest(order_id: str):
	"""A credit note takes back what is left of each invoice, and the gift card goes back."""
	for note in get_rest_notes(order_id):
		note.update_outstanding_for_self = 0
		note.flags.ignore_permissions = True
		note.insert()
		note.submit()
		settle(note.return_against, note.name)
	# The merchant's own notes too: none stays open beside an invoice still asking to be paid.
	for note in get_open_credit_notes(order_id):
		settle(note.return_against, note.name)
	# After the notes: a card that paid as money goes back against them.
	give_card_back_against(frappe.get_doc("Sales Order", order_id), get_open_credit_notes(order_id))


def settle(invoice_name: str, note_name: str):
	"""A credit note the invoice still owes is set against it."""
	owed = frappe.db.get_value("Sales Invoice", invoice_name, "outstanding_amount")
	if flt(owed) > 0 and flt(frappe.db.get_value("Sales Invoice", note_name, "outstanding_amount")) < 0:
		set_against(invoice_name, note_name)
		# What it took off may be all the sale still owed.
		mint_for(frappe.get_doc("Sales Invoice", invoice_name))


def set_against(invoice_name: str, payment_name: str, takes=None, limit: float | None = None):
	"""One payment or credit note set against an unpaid invoice, for `limit` at most, by ERPNext's own reconciliation."""
	invoice = frappe.db.get_value(
		"Sales Invoice",
		invoice_name,
		["company", "customer", "debit_to", "outstanding_amount"],
		as_dict=True,
	)
	if flt(invoice.outstanding_amount) <= 0:
		return
	# Where a company books advances on an account of their own, ERPNext looks there when told to.
	accounts = get_party_account("Customer", invoice.customer, invoice.company, include_advance=True)
	reconciliation = frappe.get_single("Payment Reconciliation")
	reconciliation.update(
		{
			"company": invoice.company,
			"party_type": "Customer",
			"party": invoice.customer,
			"receivable_payable_account": invoice.debit_to,
			"default_advance_account": accounts[1] if len(accounts) > 1 else None,
			"invoice_name": invoice_name,
			"payment_name": payment_name,
		}
	)
	reconciliation.get_unreconciled_entries()
	payments = [row.as_dict() for row in reconciliation.payments if not takes or takes(row)]
	if not payments:
		return
	if limit is not None:
		payments[0]["amount"] = min(flt(payments[0]["amount"]), limit)
	invoices = [row.as_dict() for row in reconciliation.invoices]
	reconciliation.allocate_entries(frappe._dict(invoices=invoices, payments=payments))
	reconciliation.validate_allocation()
	frappe.flags[SETTING_AGAINST] = True
	try:
		reconciliation.reconcile_allocations()
	finally:
		frappe.flags[SETTING_AGAINST] = False


def leave_the_credit_limit(journal, method=None):
	"""Journal Entry before_submit: a credit note set against an invoice adds nothing to what the buyer owes. Over their
	limit, ERPNext would refuse the goods they bring back."""
	if frappe.flags.get(SETTING_AGAINST) and journal.voucher_type == "Credit Note":
		journal.check_credit_limit = leave_unchecked


def leave_unchecked():
	"""In place of ERPNext's check on this one entry."""


def pay_credit_notes(order_id: str, capture, amount: float, credit_note: str | None = None):
	"""An unsaved Payment Entry paying the customer's credit notes back, `credit_note` then oldest first, from the
	account the money came into."""
	notes = sorted(get_open_credit_notes(order_id), key=lambda note: note.name != credit_note)
	if not notes:
		return None
	available = flt(sum(note.open for note in notes), 2)
	# Never less than what was asked for: money the provider gave back would be left out of the books in silence.
	if flt(amount - available, 2) > TOLERANCE:
		return None
	amount = min(amount, available)
	first = min(amount, notes[0].open)
	entry = get_payment_entry(
		"Sales Invoice", notes[0].name, party_amount=-first, bank_account=capture.paid_to
	)
	if undone := early_discount.undo(entry, order_id, flt(available - amount, 2)):
		first = notes[0].open
		entry.references[0].allocated_amount = -first
	left = flt(amount + undone - first, 2)
	for note in notes[1:]:
		if left <= 0:
			break
		share = min(left, note.open)
		entry.append(
			"references",
			{
				"reference_doctype": "Sales Invoice",
				"reference_name": note.name,
				"total_amount": get_account_total(note),
				"outstanding_amount": note.outstanding_amount,
				"allocated_amount": -share,
			},
		)
		left = flt(left - share, 2)
	entry.paid_amount = entry.received_amount = amount
	entry.mode_of_payment = capture.mode_of_payment
	entry.reference_no = capture.reference_no
	entry.reference_date = nowdate()
	entry.remarks = f"Refund for Sales Order {order_id}"
	return entry


def close_order(order):
	"""ERPNext keeps the invoice, so the order is closed rather than cancelled: a cancel's effects run here.
	Closing releases the points (points_orders.follow_closing)."""
	order.reload()
	order.flags.ignore_permissions = True
	order.cancel_stock_reservation_entries()
	order.update_status("Closed")
	on_sales_order_cancel(order)
	on_sales_order_stock_reservation(order)
	bump_stock(order)


def is_closed_by_credit_note(order_id: str) -> bool:
	"""A closed order nothing left the shop for, whose invoices are all credited back: to the shopper, cancelled."""
	order = frappe.db.get_value("Sales Order", order_id, ["status", "per_delivered"], as_dict=True)
	if not order or order.status != "Closed" or flt(order.per_delivered) > 0:
		return False
	invoices = get_invoices(order_id)
	return bool(invoices) and all(is_credited_back(name) for name in invoices)


def is_credited_back(invoice_name: str) -> bool:
	total = flt(frappe.db.get_value("Sales Invoice", invoice_name, "grand_total"))
	credited = frappe.get_all(
		"Sales Invoice", filters={"return_against": invoice_name, "docstatus": 1}, pluck="grand_total"
	)
	return flt(total + sum(flt(amount) for amount in credited), 2) <= TOLERANCE


@in_team_language()
def report_unbooked(refund: str, order_id: str | None = None):
	"""Money the provider sent back, or gave up sending, that the books do not show: told to the shop."""
	fields = ["amount", "status", "payment_entry", "payment_request"]
	row = frappe.db.get_value("Gateway Refund", refund, fields, as_dict=True)
	if not row:
		return
	if row.payment_entry and frappe.db.get_value("Payment Entry", row.payment_entry, "docstatus") == 1:
		return
	order_id = order_id or get_refund_order(row.payment_request)
	doctype, name = ("Sales Order", order_id) if order_id else ("Gateway Refund", refund)
	message = (
		_("The provider gave up the refund of {0} for {1}: the money is still owed to the customer.")
		if row.status == "Failed"
		else _(
			"The provider sent {0} back for {1} and nothing is booked: use Refund for exactly that amount."
		)
	).format(get_provider_amount(row), name)
	with system_user_session():
		frappe.get_doc(doctype, name).add_comment("Info", message)
	frappe.log_error(
		title="Refund not booked", message=message, reference_doctype=doctype, reference_name=name
	)
	try:
		send_to_the_shop(message, doctype, name)
	except Exception:
		frappe.log_error(title="Could not tell the shop about a refund not booked")


def get_provider_amount(refund) -> str:
	"""The refund as the provider counts it, currency said: a foreign order's books count it otherwise."""
	currency = frappe.db.get_value("Gateway Payment Request", refund.payment_request, "currency_code")
	return fmt_money(flt(refund.amount, 2), currency=currency)


def get_refund_order(payment_request: str) -> str | None:
	order_ref = frappe.db.get_value("Gateway Payment Request", payment_request, "order_ref")
	filters = {"reference_no": order_ref, "payment_type": "Receive", "docstatus": 1}
	entries = frappe.get_all("Payment Entry", filters=filters, pluck="name")
	for row in frappe.get_all(
		"Payment Entry Reference",
		filters={"parent": ["in", entries or [""]]},
		fields=["reference_doctype", "reference_name"],
	):
		if row.reference_doctype == "Sales Order":
			return row.reference_name
		billed = {"parent": row.reference_name, "sales_order": ["is", "set"]}
		if order := frappe.db.get_value("Sales Invoice Item", billed, "sales_order"):
			return order
	return None


def on_gateway_refund_update(refund, method=None):
	"""A refund the provider had taken is confirmed or given up later: the books do not follow by themselves."""
	before = refund.get_doc_before_save()
	# One without an id is being asked right now, unless it was never answered and this is what became of it.
	if not before or before.status != "Pending" or not (before.refund_id or refund.flags.answered_late):
		return
	if refund.status == "Pending" or refund.payment_entry:
		return
	if refund.status == "Failed" and (order_id := get_refund_order(refund.payment_request)):
		release_refused_cards_later(order_id, refund.payment_request)
	if refund.status == "Failed" and refund.flags.quiet:
		return
	frappe.enqueue("commera.refunds.report_unbooked", refund=refund.name, enqueue_after_commit=True)


# //// Neoffice — goods whose money went back in full do not leave the shop.
def refuse_shipping_a_refunded_order(delivery_note, method=None):
	"""Delivery Note before_submit."""
	if delivery_note.is_return:
		return
	for name in {row.against_sales_order for row in delivery_note.items if row.against_sales_order}:
		if not frappe.db.get_value("Sales Order", name, "custom_ecommerce_payment_mode"):
			continue
		if nothing_is_paid_any_more(name):
			frappe.throw(_("Order {0} was refunded in full: it cannot be shipped.").format(name))


def nothing_is_paid_any_more(order_id: str) -> bool:
	"""All the money went back, and nothing else still pays for the goods."""
	# //// Neoffice — the refund engine lives in commera/orders/refunds.py since upstream's decomposition of the orders API.
	from commera.orders.refunds import get_refund_status

	# The order page's own arithmetic: each refund once, the desk's too, this order's share of a transfer only.
	status = get_refund_status(order_id)
	# //// Neoffice — what an open credit note owes is the customer's already: the money is as good as back. An
	# //// invoice shared with another order owes this one less than it was paid, a reopened order included.
	# //// Neoffice — the status counts in the order's currency, the credit notes in the books': one to the other.
	to_books = flt(status.get("receipt_conversion")) or 1.0
	refundable, owed = flt(status["refundable_amount"]) * to_books, 0.0
	order, invoices = frappe.get_doc("Sales Order", order_id), get_invoices(order_id)
	if invoices:
		owed = get_credit_to_give(order_id, False)
		with system_user_session():
			refundable = min(refundable, get_credit_to_give(order_id))
	if refundable - owed > CENT:
		return False
	# A gift card or points pay without money: what they paid stays paid until a credit note takes it back.
	given_back = flt(status.get("amount_refunded")) * to_books + owed > CENT
	if not given_back and not took_back_beside_money(order, invoices):
		return False
	# Judged on this order's own lines, credit notes counted in: an invoice can bill other orders too.
	if invoices:
		if a_discount_card_pays_goods(order):
			return False
		filters = {"sales_order": order_id, "docstatus": 1}
		lines = frappe.get_all("Sales Invoice Item", filters=filters, pluck="base_net_amount")
		return flt(sum(flt(amount) for amount in lines), 2) <= TOLERANCE
	return not get_card_receipts({order_id: order}) or ledger.was_noted(order.get(CARD), f"back {order_id}")


def a_discount_card_pays_goods(order) -> bool:
	"""A card that lowered the price still pays for goods nobody credited. Their worth is read before its discount, which
	brings the net lines of the invoice down to nothing from the start."""
	if not is_paid_by_a_discount_card(order):
		return False
	filters = {"sales_order": order.name, "docstatus": 1}
	worth = frappe.get_all("Sales Invoice Item", filters=filters, pluck="base_amount")
	return flt(sum(flt(amount) for amount in worth), 2) > TOLERANCE


def took_back_beside_money(order, invoices: list) -> bool:
	"""The credit notes gave back the gift card or the points of the order, and no money ever moved. What no invoice bills
	yet is still to be paid: it may leave."""
	if not invoices:
		return False
	filters = {"parent": ["in", invoices], "sales_order": order.name}
	billed = {}
	for row in frappe.get_all("Sales Invoice Item", filters=filters, fields=["so_detail", "qty"]):
		billed[row.so_detail] = billed.get(row.so_detail, 0) + flt(row.qty)
	if any(flt(row.qty) - billed.get(row.name, 0) > 0.001 for row in order.items):
		return False
	if order.get(CARD) and get_part_given_back(order) > CENT:
		return True
	filters = {"return_against": ["in", invoices], "docstatus": 1, "loyalty_points": ["<", 0]}
	return bool(frappe.db.exists("Sales Invoice", filters))


# //// Neoffice — a cancelled order asks for no more money: its request would print a QR bill for money given back.
def void_payment_requests(order_id: str):
	filters = {
		"reference_doctype": "Sales Order",
		"reference_name": order_id,
		"docstatus": 1,
		"status": ["!=", "Paid"],
	}
	for name in frappe.get_all("Payment Request", filters=filters, pluck="name"):
		request = frappe.get_doc("Payment Request", name)
		request.flags.ignore_permissions = True
		request.flags.ignore_links = True  # a payment's row keeps naming it: that trace stays
		request.cancel()


def void_requests_on_cancel(order, method=None):
	"""Sales Order on_cancel, after ERPNext's, which detached the payments and so reopened their request; ERPNext
	also refuses to cancel an order whose request is still submitted. The shop's own cancel only."""
	if not order.flags.commera_cancel:
		return
	void_payment_requests(order.name)
	# One that stays "Paid" is the trace of money received, not a reason to refuse the cancel.
	order.ignore_linked_doctypes = (*(order.get("ignore_linked_doctypes") or ()), "Payment Request")
