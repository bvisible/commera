# //// Neoffice — added file (no upstream equivalent)
"""The goods that come back on a Delivery Note: what ERPNext credits itself is not credited twice, and the latest balance of
the invoice is read first. Everything here runs beside upstream's delivery_note.py."""

import frappe
from frappe.utils import cint, flt

from commera.discounts import document_shares
from commera.discounts.neo_pricing import get_code_part
from commera.doc_events import delivery_note as upstream
from commera.orders import exchanges, picking, return_requests
from commera.orders.serials import take_only_serials
from commera.refunds import get_account_total, settle

RETURN_REMARK_PREFIX = "Goods returned with "  # then the return note: see before_cancel


def before_submit(delivery_note, method=None):
	"""Commera credits the invoices of a returned order by itself. With ERPNext's "Issue Credit Note"
	ticked as well, the goods were credited twice, the second time by a note tied to no invoice, on which a later
	refund stopped after the money had left (orders/refunds.py)."""
	take_only_serials(delivery_note)  # see orders/serials.py
	if not delivery_note.is_return:
		picking.refuse_unanswered_stamp(delivery_note.name)
	if not delivery_note.is_return or not delivery_note.get("issue_credit_note"):
		return
	# Upstream credits the shop's own orders only: any other sale keeps the box, or nobody would credit its goods.
	store_orders = upstream.get_store_orders(delivery_note)
	if not all(item.so_detail and item.against_sales_order in store_orders for item in delivery_note.items):
		return
	if upstream.get_invoiced_lines([item.so_detail for item in delivery_note.items]):
		delivery_note.issue_credit_note = 0


def on_submit(delivery_note, method=None):
	"""After upstream's, which has written the credit note of a return (neoffice_hooks.py)."""
	if delivery_note.is_return:
		written = get_credit_notes_written(delivery_note)
		return_requests.follow_return_note(delivery_note, credit_notes=written)
	else:
		picking.leave_with_label(delivery_note.name)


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
		.where(credit.remarks == f"{RETURN_REMARK_PREFIX}{return_note.name}")
		.orderby(credit.name)
	).run(pluck=True)


def on_cancel(delivery_note, method=None):
	"""The goods did not come back after all: the buyer's request waits for them again."""
	if delivery_note.is_return:
		return_requests.forget_return_note(delivery_note)


# A return that also takes back goods sold without an order keeps ERPNext's own credit note
# (before_submit), which holds the lines of the order too: they were credited a second time here.
def leave_out_credited_lines(return_note, items: list) -> list:
	if not items or not return_note.get("issue_credit_note"):
		return items
	credit = frappe.qb.DocType("Sales Invoice")
	line = frappe.qb.DocType("Sales Invoice Item")
	credited = set(
		frappe.qb.from_(line)
		.join(credit)
		.on(credit.name == line.parent)
		.select(line.so_detail)
		.distinct()
		.where(line.so_detail.isin(list({item.so_detail for item in items})))
		.where(line.delivery_note == return_note.name)
		.where(credit.is_return == 1)
		.where(credit.docstatus == 1)
		.run(pluck=True)
	)
	return [item for item in items if item.so_detail not in credited]


def complete_the_amounts(credit_note, invoice, return_note: str | None):
	"""What a credit note of ours has beyond upstream's, before it is saved."""
	from commera.orders.copied_discount import share  # which loads this file

	# ERPNext refuses the whole code its mapper puts on goods worth less, before the share is counted when a note is saved.
	share(credit_note, invoice)
	take_off_the_invoice(credit_note, invoice)
	if return_note:
		credit_note.remarks = f"{RETURN_REMARK_PREFIX}{return_note}"  # see before_cancel
		credit_note.flags.returned_parcel = frappe.db.get_value(
			"Delivery Note", return_note, "return_against"
		)
		exchanges.keep_the_note_open(credit_note)


def settle_with_the_invoice(credit_note):
	"""The part a partly paid invoice still asks is taken off by the note, once the new item of an exchange is paid."""
	exchanges.settle(credit_note)
	settle(credit_note.return_against, credit_note.name)
	return credit_note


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


# Upstream's own count in save_credit_note, for orders/desk_returns.py, which makes its credit note itself: a change
# there is made here too.
def count_the_goods_alone(credit_note, invoice, delivery=()):
	"""The amounts of a credit note whose lines are chosen: no shipping, and its share of the order's discount.
	`delivery`: its rows the merchant gives back too (orders/returned_delivery.py)."""
	credit_note.shipping_rule = None
	kept = {id(row) for row in delivery}
	credit_note.taxes = [tax for tax in credit_note.taxes if tax.charge_type != "Actual" or id(tax) in kept]
	for index, tax in enumerate(credit_note.taxes, start=1):
		tax.idx = index

	credit_note.calculate_taxes_and_totals()
	# An invoice of several orders, and the goods of one without a discount: nothing is left to share.
	if document_shares.leave_the_others_discount(credit_note, by_the_shop=True):
		return
	if (
		flt(invoice.discount_amount)
		and flt(invoice.total) > 0
		and not flt(invoice.get("custom_code_order_discount"))
	):
		share = abs(flt(credit_note.total)) / flt(invoice.total)
		credit_note.additional_discount_percentage = 0
		credit_note.discount_amount = -flt(
			flt(invoice.discount_amount) * share, credit_note.precision("discount_amount")
		)
		credit_note.calculate_taxes_and_totals()
	leave_the_delivery_discount(credit_note, invoice, bool(kept))


# A gift card, a discount of the invoice, pays the delivery too, which is not credited: ERPNext
# refused the return. With a code too, it put the whole card on the first article that came back.
# A return note (orders/neo_returns.py) shares its parcel's discount the same way.
def leave_the_delivery_discount(credit_note, invoice, with_delivery=False):
	code = flt(invoice.get("custom_code_order_discount"))
	discount = flt(invoice.discount_amount) - code
	if discount <= 0 or not flt(invoice.total):
		return
	filters = {"return_against": invoice.name, "is_return": 1, "docstatus": 1}
	fields = ["total", "discount_amount", "custom_code_order_discount"]
	if with_delivery:
		fields += ["grand_total", "loyalty_amount"]  # what went back already
	earlier = frappe.get_all(credit_note.doctype, filters=filters, fields=fields)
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
