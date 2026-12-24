# //// Neoffice — added file (no upstream equivalent)
"""The goods that come back on a Delivery Note: what ERPNext credits itself is not credited twice, and the latest balance of
the invoice is read first."""

import frappe
from frappe.utils import cint, flt

from commera.discounts.neo_pricing import get_code_part
from commera.doc_events import delivery_note as upstream
from commera.orders import picking, return_requests
from commera.orders.serials import take_only_serials
from commera.refunds import get_account_total


def before_submit(delivery_note, method=None):
	"""Commera credits the invoices of a returned order by itself. With ERPNext's "Issue Credit Note"
	ticked as well, the goods were credited twice, the second time by a note tied to no invoice, on which a later
	refund stopped after the money had left (orders/refunds.py)."""
	take_only_serials(delivery_note)  # see orders/serials.py
	if not delivery_note.is_return:
		picking.refuse_unanswered_stamp(delivery_note.name)
	if not delivery_note.is_return or not delivery_note.get("issue_credit_note"):
		return
	order_lines = [item.so_detail for item in delivery_note.items]
	if all(order_lines) and upstream.get_invoiced_lines(order_lines):
		delivery_note.issue_credit_note = 0


# The credit note took these goods off what the buyer owes: a return cancelled alone left the invoice lowered
# for goods that never came back, and nothing said it. ERPNext refuses the same way for a credit note of its own.
def before_cancel(delivery_note, method=None):
	if not delivery_note.is_return:
		return
	if notes := get_credit_notes_written(delivery_note):
		frappe.throw(
			frappe._(
				"Cancel the credit note {0} first: it was written for the pieces of this return."
			).format(", ".join(notes))
		)


def get_credit_notes_written(return_note) -> list[str]:
	credit, line = frappe.qb.DocType("Sales Invoice"), frappe.qb.DocType("Sales Invoice Item")
	return (
		frappe.qb.from_(credit)
		.join(line)
		.on(line.parent == credit.name)
		.select(credit.name)
		.distinct()
		.where(line.so_detail.isin([item.so_detail for item in return_note.items if item.so_detail] or [""]))
		.where((credit.docstatus == 1) & (credit.is_return == 1))
		.where(credit.remarks == f"{upstream.RETURN_REMARK_PREFIX}{return_note.name}")
		.orderby(credit.name)
	).run(pluck=True)


def on_cancel(delivery_note, method=None):
	"""The goods did not come back after all: the buyer's request waits for them again."""
	if delivery_note.is_return:
		return_requests.forget_return_note(delivery_note)


# A return that also takes back goods sold without an order keeps ERPNext's own credit note
# (before_submit), which holds the lines of the order too: they were credited a second time here.
def get_lines_credited_by_erpnext(return_note, so_details: set) -> set:
	credit = frappe.qb.DocType("Sales Invoice")
	line = frappe.qb.DocType("Sales Invoice Item")
	return set(
		frappe.qb.from_(line)
		.join(credit)
		.on(credit.name == line.parent)
		.select(line.so_detail)
		.distinct()
		.where(line.so_detail.isin(list(so_details)))
		.where(line.delivery_note == return_note.name)
		.where(credit.is_return == 1)
		.where(credit.docstatus == 1)
		.run(pluck=True)
	)


# Upstream leaves the credit note with a balance of its own beside an invoice that still asks for the
# whole sale: the customer was asked for goods they had sent back, until somebody matched the two by hand.
def take_off_the_invoice(credit_note, invoice):
	"""ERPNext's own box, "Update Outstanding for Self", unticked: what comes back is taken off what the invoice asks."""
	require_the_latest_balance(invoice)
	# Ticked when it is worth more. ERPNext does that itself, but reads the two amounts as if in one currency.
	credit_note.party_account_currency = invoice.party_account_currency
	worth = -get_account_total(credit_note)
	owed = flt(invoice.outstanding_amount)
	credit_note.update_outstanding_for_self = cint(flt(worth - owed, 2) > 0)


def require_the_latest_balance(invoice):
	"""ERPNext counts the new balance from what this transaction saw first. A payment another request booked between
	that and the invoice's lock would be written over."""
	seen = frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")
	if flt(seen) != flt(invoice.outstanding_amount):
		frappe.throw(frappe._("The balance changed. Refresh the order and check its payments."))


# Cut out of save_credit_note, unchanged: orders/desk_returns.py makes its credit note with it.
def count_the_goods_alone(credit_note, invoice, delivery=()):
	"""The amounts of a credit note whose lines are chosen: no shipping, and its share of the order's discount.
	`delivery`: its rows the merchant gives back too (orders/returned_delivery.py)."""
	credit_note.shipping_rule = None
	kept = {id(row) for row in delivery}
	credit_note.taxes = [tax for tax in credit_note.taxes if tax.charge_type != "Actual" or id(tax) in kept]
	for index, tax in enumerate(credit_note.taxes, start=1):
		tax.idx = index

	credit_note.calculate_taxes_and_totals()
	if flt(invoice.discount_amount) and not flt(invoice.get("custom_code_order_discount")):
		share = abs(flt(credit_note.total)) / flt(invoice.total)
		credit_note.additional_discount_percentage = 0
		credit_note.discount_amount = -flt(
			flt(invoice.discount_amount) * share, credit_note.precision("discount_amount")
		)
		credit_note.calculate_taxes_and_totals()
	leave_the_delivery_discount(credit_note, invoice, bool(kept))


# A gift card, a discount of the invoice, pays the delivery too, which is not credited: ERPNext
# refused the return. With a code too, it put the whole card on the first article that came back.
def leave_the_delivery_discount(credit_note, invoice, with_delivery=False):
	code = flt(invoice.get("custom_code_order_discount"))
	discount = flt(invoice.discount_amount) - code
	if discount <= 0 or not flt(invoice.total):
		return
	filters = {"return_against": invoice.name, "is_return": 1, "docstatus": 1}
	# grand_total, loyalty_amount: what went back already, for a delivery given back too.
	fields = ["total", "discount_amount", "custom_code_order_discount", "grand_total", "loyalty_amount"]
	earlier = frappe.get_all("Sales Invoice", filters=filters, fields=fields)
	share = abs(flt(credit_note.total)) / flt(invoice.total)
	left = discount - sum(abs(row.discount_amount) - abs(row.custom_code_order_discount) for row in earlier)
	is_last = abs(credit_note.total) + sum(abs(row.total) for row in earlier) >= flt(invoice.total) - 0.005
	by_code = 0
	if code:  # saving the credit note adds the part of the code to its other discount
		by_code = get_code_part(credit_note)
		credit_note.custom_code_order_discount = 0
	credit_note.additional_discount_percentage = 0
	credit_note.discount_amount = 0
	credit_note.calculate_taxes_and_totals()
	asked = abs(flt(credit_note.grand_total))
	points = flt(invoice.get("loyalty_amount"))
	# The points of these goods come back too (commera_loyalty/returns.py).
	worth = max(asked - points * share, 0)
	taken = 1  # what the total loses for each franc of discount: a fixed charge bears none of a net one
	if credit_note.apply_discount_on == "Net Total" and flt(credit_note.net_total):
		fixed = sum(abs(flt(tax.tax_amount)) for tax in credit_note.taxes if tax.charge_type == "Actual")
		taken = (asked - fixed) / abs(flt(credit_note.net_total)) or 1
	wanted = left if is_last else min(discount * share, left)
	if with_delivery:  # never more money back than was paid: the card takes the rest.
		back = sum(abs(flt(row.grand_total)) - abs(flt(row.loyalty_amount)) for row in earlier)
		money = flt(invoice.grand_total) - points - back
		wanted = min(max(wanted, (worth - money) / taken - by_code), left)
	discount = max(min(wanted, worth / taken - by_code), 0)
	credit_note.discount_amount = -flt(discount, credit_note.precision("discount_amount"))
	credit_note.calculate_taxes_and_totals()
