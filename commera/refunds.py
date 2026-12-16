# //// Neoffice — added file (no upstream equivalent). Money given back the ERP's way: the provider first, then a
# //// credit note for what is undone, then the Payment Entry that pays it. An invoice is never cancelled.
"""Refunds and cancellations of paid or invoiced orders.

Callers authorize access first and run the writing calls inside system_user_session().
"""

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe import _
from frappe.utils import cint, flt, nowdate

from commera.commera_loyalty.orders import give_card_back
from commera.compat import make_sales_return
from commera.plugin_events import on_sales_order_cancel, on_sales_order_stock_reservation
from commera.storefront_cache import bump_stock

# Cash rounding leaves a few cents between a note's totals and its balance.
TOLERANCE = 0.05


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


def get_open_credit_notes(order_id: str) -> list:
	"""The credit notes that still owe the customer money, oldest first."""
	return frappe.get_all(
		"Sales Invoice",
		filters={
			"name": ["in", get_order_documents(order_id) or [""]],
			"is_return": 1,
			"outstanding_amount": ["<", 0],
		},
		fields=["name", "grand_total", "rounded_total", "outstanding_amount"],
		order_by="creation asc",
	)


def get_refunded_amount(order_id: str, captures: list) -> float:
	"""Money already given back: the payments out that carry a capture's reference, or that pay this order's
	invoices and credit notes."""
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
		fields=["name", "paid_amount"],
	)
	refunded = {row.name: flt(row.paid_amount) for row in by_reference}

	documents = [order_id, *get_order_documents(order_id)]
	rows = frappe.get_all(
		"Payment Entry Reference",
		filters={"reference_name": ["in", documents], "docstatus": 1},
		fields=["parent", "allocated_amount"],
	)
	others = {row.parent for row in rows} - set(refunded)
	paid_out = set(
		frappe.get_all(
			"Payment Entry", filters={**filters, "name": ["in", list(others) or [""]]}, pluck="name"
		)
	)
	for row in rows:
		if row.parent in paid_out:
			refunded[row.parent] = refunded.get(row.parent, 0) + abs(flt(row.allocated_amount))
	return flt(sum(refunded.values()), 2)


def ask_the_provider(capture, amount: float):
	"""The money goes back at the provider before the ERP writes anything, so a refusal leaves no trace in the
	books. The provider's call commits. Returns the Gateway Refund to tie to the Payment Entry, or None when no
	provider holds this money."""
	if not capture.reference_no:
		return None
	filters = {"order_ref": capture.reference_no, "gateway": capture.mode_of_payment}
	request = frappe.db.get_value("Gateway Payment Request", filters, "name")
	if not request:
		return None

	# A refund the provider made that the books never took (made there, or a failure after its yes). One still
	# unanswered has no provider id. A locking read: a refund another click is booking is waited for.
	filters = {
		"payment_request": request,
		"payment_entry": ["is", "not set"],
		"status": ["!=", "Failed"],
		"refund_id": ["is", "set"],
	}
	unbooked = frappe.db.get_values(
		"Gateway Refund", filters, ["name", "amount"], as_dict=True, order_by="creation asc", for_update=True
	)
	if unbooked:
		match = next((row for row in unbooked if flt(row.amount, 2) == flt(amount, 2)), None)
		if not match:
			frappe.throw(
				_(
					"{0} was already sent back at the provider and is not booked: refund exactly that amount"
					" to book it."
				).format(flt(unbooked[0].amount, 2))
			)
		return frappe.get_doc("Gateway Refund", match.name)

	refund = frappe.get_doc("Gateway Payment Request", request).create_refund(amount)
	if refund.status == "Failed":
		# Nothing else is written yet: the refusal is kept, or its amount stays held.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		frappe.throw(_("The payment provider refused the refund: nothing was booked."))
	# Held until the books name it: another click must not read it as unbooked.
	frappe.db.get_value("Gateway Refund", refund.name, "name", for_update=True)
	return refund


def get_rest_notes(order_id: str) -> list:
	"""Unsaved credit notes for everything no earlier one took back, one per invoice of the order."""
	notes = []
	for invoice_name in get_invoices(order_id):
		note = make_sales_return(invoice_name)
		note.set("items", [row for row in note.items if flt(row.qty)])
		if not note.items:
			continue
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


def require_credit(order_id: str, amount: float, full: bool):
	"""Refuse, before the provider is asked, what no credit note covers. A full refund makes the notes itself; a
	partial one pays the merchant's, with the lines and VAT they chose."""
	available = -sum(flt(note.outstanding_amount) for note in get_open_credit_notes(order_id))
	if full:
		for note in get_rest_notes(order_id):
			total = -flt(note.rounded_total or note.grand_total)
			owed = flt(frappe.db.get_value("Sales Invoice", note.return_against, "outstanding_amount"))
			available += max(0, total - owed)
	if flt(amount - available, 2) > TOLERANCE:
		frappe.throw(
			_(
				"Create the credit note on invoice {0} first, with the lines and VAT to give back: Refund then"
				" pays it."
			).format(", ".join(get_invoices(order_id)))
		)


def credit_the_rest(order_id: str):
	"""The gift card goes back, and a credit note takes back what is left of each invoice."""
	give_card_back(frappe.get_doc("Sales Order", order_id))
	for note in get_rest_notes(order_id):
		note.update_outstanding_for_self = 0
		note.flags.ignore_permissions = True
		note.insert()
		note.submit()
		settle(note.return_against, note.name)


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
	first = min(amount, -flt(notes[0].outstanding_amount))
	entry = get_payment_entry(
		"Sales Invoice", notes[0].name, party_amount=-first, bank_account=capture.paid_to
	)
	left = flt(amount - first, 2)
	for note in notes[1:]:
		if left <= 0:
			break
		share = min(left, -flt(note.outstanding_amount))
		entry.append(
			"references",
			{
				"reference_doctype": "Sales Invoice",
				"reference_name": note.name,
				"total_amount": note.rounded_total or note.grand_total,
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
