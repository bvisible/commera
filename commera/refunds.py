# //// Neoffice — added file (no upstream equivalent). Money given back the ERP's way: the provider first, then a
# //// credit note for what is undone, then the Payment Entry that pays it. An invoice is never cancelled.
"""Refunds and cancellations of paid or invoiced orders.

Callers authorize access first and run the writing calls inside system_user_session().
"""

from contextlib import contextmanager
from functools import partial

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from filelock import FileLock, Timeout
from frappe import _
from frappe.utils import cint, flt, fmt_money, get_site_path, nowdate, sha256_hash

from commera.commera_b2b.customizations import REFUNDED_ORDER_FIELD
from commera.commera_loyalty.orders import give_card_back_against
from commera.commera_swiss_payments.bridge import send_to_the_shop
from commera.compat import make_sales_return
from commera.core import system_user_session
from commera.plugin_events import on_sales_order_cancel, on_sales_order_stock_reservation
from commera.storefront_cache import bump_stock

# Cash rounding leaves a few cents between a note's totals and its balance.
TOLERANCE = 0.05
CENT = 0.005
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
def order_money_lock(order_id: str):
	"""The same hold for a gesture that asks a provider, whose call commits midway: released only at the end."""
	taken = acquire_order(order_id)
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


def get_received_amount(order_id: str, captures: list) -> float:
	"""What came in for this order: a single transfer can pay several. Only what is set against the order's own
	documents counts: ERPNext detaches a cancelled order's line, and what it paid is then no other order's."""
	shares = get_order_shares(order_id)
	references = get_entry_references([row.name for row in captures])
	rows = (row for capture in captures for row in references.get(capture.name, []))
	return flt(sum(abs(flt(row.allocated_amount)) * shares.get(row.reference_name, 0) for row in rows), 2)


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
	entries = frappe.get_all(
		"Payment Entry",
		filters={**filters, "name": ["in", [*by_reference, *naming] or [""]]},
		fields=["name", "paid_amount", REFUNDED_ORDER_FIELD],
	)
	named = get_entry_references([row.name for row in entries])
	# One that names no document is the order's it was booked for, not every order's of the same transfer.
	amounts = (
		get_order_amount(row.paid_amount, named.get(row.name, []), shares)
		for row in entries
		if named.get(row.name) or row[REFUNDED_ORDER_FIELD] in (None, "", order_id)
	)
	return flt(sum(amounts), 2)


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


def ask_the_provider(order_id: str, capture, amount: float):
	"""The money goes back at the provider before the ERP writes anything, so a refusal leaves no trace in the
	books. Its answer is committed at once. Returns the Gateway Refund to tie to the Payment Entry (book it only
	when its status is Processed), or None when no provider holds this money."""
	if not capture.reference_no:
		return None
	filters = {"order_ref": capture.reference_no, "gateway": capture.mode_of_payment}
	request = frappe.db.get_value(
		"Gateway Payment Request", filters, ["name", "currency_code", "amount"], as_dict=True
	)
	if not request:
		return None
	rate = get_provider_rate(request.currency_code, request.amount, capture)

	# A refund the provider took that the books never did (made there, or a failure after its yes). One still
	# unanswered has no provider id.
	unbooked = frappe.get_all(
		"Gateway Refund",
		filters={
			"payment_request": request.name,
			"payment_entry": ["is", "not set"],
			"status": ["!=", "Failed"],
			"refund_id": ["is", "set"],
		},
		fields=["name", "amount"],
		order_by="creation asc",
	)
	if unbooked:
		match = next((row for row in unbooked if flt(row.amount, 2) == flt(amount * rate, 2)), None)
		if not match:
			frappe.throw(
				_(
					"{0} was already sent back at the provider and is not booked: refund exactly that amount"
					" to book it."
				).format(flt(unbooked[0].amount / rate, 2))
			)
		return frappe.get_doc("Gateway Refund", match.name)

	refund = frappe.get_doc("Gateway Payment Request", request.name).create_refund(flt(amount * rate, 2))
	if refund.status == "Failed":
		# Nothing else is written yet: the refusal is kept, or its amount stays held.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		frappe.throw(_("The payment provider refused the refund: nothing was booked."))
	# The money is on its way: the provider's answer is kept whatever the books do next.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	if refund.status == "Processed":
		watch_unbooked(refund.name, order_id)
	return refund


def refund_for_entry(entry):
	"""A refund written at the desk: the provider is asked before the entry is submitted, in its own currency.
	A refund it already took and the books did not is booked by this entry, never asked twice."""
	if entry.payment_type != "Pay" or not entry.reference_no:
		return
	# The order's Refund ties its own before submitting; an amended entry keeps its original's.
	original = entry.name
	while amended_from := frappe.db.get_value("Payment Entry", original, "amended_from"):
		original = amended_from
	asked = {"payment_entry": ["in", [entry.name, original]], "status": ["!=", "Failed"]}
	if frappe.db.exists("Gateway Refund", asked):
		return

	filters = {"order_ref": entry.reference_no, "gateway": entry.mode_of_payment}
	request = frappe.db.get_value("Gateway Payment Request", filters, ["name", "status"], as_dict=True)
	if not request:
		return
	waiting = {
		"payment_request": request.name,
		"payment_entry": ["is", "not set"],
		"status": ["!=", "Failed"],
	}
	if request.status not in ("Paid", "Partially Refunded") and not frappe.db.exists(
		"Gateway Refund", waiting
	):
		return

	captures = frappe.get_all(
		"Payment Entry",
		filters={"reference_no": entry.reference_no, "payment_type": "Receive", "docstatus": 1},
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
	order_id = get_refund_order(request.name)
	with order_money_lock(order_id or request.name):
		refund = ask_the_provider(order_id, capture, flt(entry.paid_amount))
		if refund.status != "Processed":
			frappe.throw(not_confirmed_yet())
		refund.db_set("payment_entry", entry.name)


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
			note.run_method("calculate_taxes_and_totals")
		else:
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
			row.tax_amount = min(0, flt(row.tax_amount) - credited)
	note.run_method("calculate_taxes_and_totals")


def require_whole_credit(order_id: str):
	"""Refuse to cancel what credit notes can no longer take back whole: a price given back on every unit leaves
	no quantity to credit the rest with. Invoices that bill other orders too are not judged."""
	shares = get_order_shares(order_id)
	rest = {}
	for note in get_rest_notes(order_id):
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
			frappe.throw(
				_(
					"The credit notes of invoice {0} take back its quantities but not its whole amount: the shop"
					" has to finish the credit before the order can be cancelled."
				).format(name)
			)


def get_credit_to_give(order_id: str, full: bool = True) -> float:
	"""What the credit notes owe the customer on this order; with `full`, what the rest of them would add."""
	notes = get_open_credit_notes(order_id)
	if not full:
		return flt(sum(note.open for note in notes), 2)
	owed = {}
	for note in notes:
		owed[note.return_against] = owed.get(note.return_against, 0) + note.open
	for note in get_rest_notes(order_id):
		currency = frappe.db.get_value("Sales Invoice", note.return_against, "party_account_currency")
		note.party_account_currency = currency
		owed[note.return_against] = owed.get(note.return_against, 0) - get_account_total(note)
	# Settling sets the notes against all their invoice still asks, another order's part included: one customer
	# owes it. Only what is left comes back.
	available = 0.0
	for invoice, amount in owed.items():
		outstanding = flt(frappe.db.get_value("Sales Invoice", invoice, "outstanding_amount"))
		available += max(0, amount - max(0, outstanding))
	return flt(available, 2)


def require_credit(order_id: str, amount: float, full: bool):
	"""Refuse, before the provider is asked, what no credit note covers. A full refund makes the notes itself; a
	partial one pays the merchant's, with the lines and VAT they chose."""
	if flt(amount - get_credit_to_give(order_id, full), 2) > (TOLERANCE if full else CENT):
		throw_credit_note_needed(order_id)


def throw_credit_note_needed(order_id: str):
	frappe.throw(
		_(
			"Create the credit note on invoice {0} first, with the lines and VAT to give back: Refund then pays it."
		).format(", ".join(get_invoices(order_id)))
	)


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
	"""A credit note the invoice still owes is set against it, by ERPNext's own reconciliation."""
	invoice = frappe.db.get_value(
		"Sales Invoice",
		invoice_name,
		["company", "customer", "debit_to", "outstanding_amount"],
		as_dict=True,
	)
	note_owes = flt(frappe.db.get_value("Sales Invoice", note_name, "outstanding_amount"))
	if flt(invoice.outstanding_amount) <= 0 or note_owes >= 0:
		return
	reconciliation = frappe.get_single("Payment Reconciliation")
	reconciliation.update(
		{
			"company": invoice.company,
			"party_type": "Customer",
			"party": invoice.customer,
			"receivable_payable_account": invoice.debit_to,
			"invoice_name": invoice_name,
			"payment_name": note_name,
		}
	)
	reconciliation.get_unreconciled_entries()
	reconciliation.allocate_entries(
		frappe._dict(
			invoices=[row.as_dict() for row in reconciliation.invoices],
			payments=[row.as_dict() for row in reconciliation.payments],
		)
	)
	reconciliation.validate_allocation()
	reconciliation.reconcile_allocations()


def pay_credit_notes(order_id: str, capture, amount: float):
	"""An unsaved Payment Entry paying the customer's credit notes back, oldest first, from the account the
	money came into."""
	notes = get_open_credit_notes(order_id)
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
	left = flt(amount - first, 2)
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
	if not before or before.status != "Pending" or not before.refund_id:
		return
	if refund.status == "Pending" or refund.payment_entry:
		return
	frappe.enqueue("commera.refunds.report_unbooked", refund=refund.name, enqueue_after_commit=True)
