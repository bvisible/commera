import frappe
from frappe.utils import cint, flt  # //// Neoffice — cint

from commera.compat import make_sales_return
from commera.core import latest_committed_reads, system_user_session
from commera.discounts.pricing import get_code_part  # //// Neoffice
from commera.orders import (
	picking,  # //// Neoffice — the Swiss Post label of a package
	return_requests,  # //// Neoffice — the buyer's request follows the return
)
from commera.orders.serials import take_only_serials  # //// Neoffice — see its header
from commera.refunds import get_account_total, settle  # //// Neoffice — see take_off_the_invoice

RETURN_REMARK_PREFIX = "Goods returned with "  # //// Neoffice — then the return note: see before_cancel


def before_submit(delivery_note, method=None):
	"""//// Neoffice — Commera credits the invoices of a returned order by itself. With ERPNext's "Issue Credit Note"
	ticked as well, the goods were credited twice, the second time by a note tied to no invoice, on which a later
	refund stopped after the money had left (orders/refunds.py)."""
	take_only_serials(delivery_note)  # //// Neoffice — see orders/serials.py
	if not delivery_note.is_return:
		picking.refuse_unanswered_stamp(delivery_note.name)  # //// Neoffice
	if not delivery_note.is_return or not delivery_note.get("issue_credit_note"):
		return
	order_lines = [item.so_detail for item in delivery_note.items]
	if all(order_lines) and get_invoiced_lines(order_lines):
		delivery_note.issue_credit_note = 0


def on_submit(delivery_note, method=None):
	if delivery_note.is_return:
		# //// Neoffice — the desk's returns window writes the credit note of what it takes back: a second one here
		# //// would credit the same goods twice.
		written = (
			[] if delivery_note.flags.credited_by_the_return_window else create_credit_notes(delivery_note)
		)
		return_requests.follow_return_note(delivery_note, credit_notes=written)  # //// Neoffice
		announce_returns(delivery_note)
	else:
		picking.leave_with_label(delivery_note.name)  # //// Neoffice


# //// Neoffice — the credit note took these goods off what the buyer owes: a return cancelled alone left the invoice lowered
# //// for goods that never came back, and nothing said it. ERPNext refuses the same way for a credit note of its own.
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
	"""//// Neoffice — the goods did not come back after all: the buyer's request waits for them again."""
	if delivery_note.is_return:
		return_requests.forget_return_note(delivery_note)


def announce_returns(note):
	from commera.orders.packages import read_package_shipments
	from commera.orders.status import get_fulfilment_status
	from commera.plugin_events import STORE_ORDER_TYPE, fire_event

	if note.return_against:
		shipment = read_package_shipments([note.return_against]).get(note.return_against)
		if shipment and shipment.custom_shipment_status == "RTO":
			return
	order_names = {item.against_sales_order for item in note.items if item.against_sales_order}
	if not order_names:
		return
	orders = frappe.get_all(
		"Sales Order",
		filters={"name": ["in", list(order_names)], "order_type": STORE_ORDER_TYPE},
		pluck="name",
	)
	for order in orders:
		status = get_fulfilment_status(order)
		if status not in ("Returned", "Partially Returned"):
			continue
		fire_event("order_fulfilled", "Sales Order", order)
		fire_event(
			"order_returned",
			"Sales Order",
			order,
			data={"status": status, "partial": status == "Partially Returned", "delivery_note": note.name},
			key=note.name,
		)


@latest_committed_reads()
def create_credit_notes(return_note):
	written = []  # //// Neoffice — the names of the credit notes, for the buyer's request
	so_details = {item.so_detail for item in return_note.items if item.so_detail}
	if so_details and return_note.get("issue_credit_note"):  # //// Neoffice — still ticked: see before_submit
		so_details -= get_lines_credited_by_erpnext(return_note, so_details)
	if not so_details:
		return written  # //// Neoffice
	invoiced = get_invoiced_lines(list(so_details))
	parcel_qty = {}
	for item in return_note.items:
		if item.so_detail in so_details:  # //// Neoffice — get_lines_credited_by_erpnext
			key = (item.so_detail, item.dn_detail)
			parcel_qty[key] = parcel_qty.get(key, 0) + abs(flt(item.qty))

	# A parcel can be invoiced partly on its own and partly against the order.
	parcels = {item.dn_detail for item in return_note.items if item.dn_detail}
	parcel_bills = {row.name for row in invoiced if row.dn_detail in parcels}
	order_bills = {row.name for row in invoiced if not row.dn_detail}
	with system_user_session():
		if parcel_bills and order_bills:
			# Take the same lock order even when concurrent returns prioritise different parcels.
			frappe.db.get_values(
				"Sales Invoice",
				{"name": ["in", sorted(parcel_bills | order_bills)]},
				order_by="name asc",
				for_update=True,
			)
		for invoice_name in sorted(parcel_bills):
			written.append(
				save_credit_note(invoice_name, parcel_qty, return_note.name)
			)  # //// Neoffice — kept
			if not any(parcel_qty.values()):
				return [note.name for note in written if note]  # //// Neoffice

		order_qty = {}
		for (order_line, _), qty in parcel_qty.items():
			order_qty[order_line] = order_qty.get(order_line, 0) + qty
		for invoice_name in sorted(order_bills):
			written.append(
				save_credit_note(invoice_name, order_qty, return_note.name)
			)  # //// Neoffice — kept
			if not any(order_qty.values()):
				break
	return [note.name for note in written if note]  # //// Neoffice


# //// Neoffice — a return that also takes back goods sold without an order keeps ERPNext's own credit note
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


def get_invoiced_lines(so_details: list) -> list:
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	return (
		frappe.qb.from_(sales_invoice_item)
		.join(sales_invoice)
		.on(sales_invoice.name == sales_invoice_item.parent)
		.select(sales_invoice.name, sales_invoice_item.dn_detail)
		.distinct()
		.where(sales_invoice_item.so_detail.isin(so_details))
		.where(sales_invoice.docstatus == 1)
		.where(sales_invoice.is_return == 0)
	).run(as_dict=True)


def creditable_stock(invoice):
	"""Lock posted credits too. The mapper may still see a snapshot from before the invoice lock."""
	remaining = {row.name: abs(flt(row.qty)) * (flt(row.conversion_factor) or 1) for row in invoice.items}
	credits = frappe.db.get_values(
		"Sales Invoice",
		{"return_against": invoice.name, "docstatus": 1, "is_return": 1},
		"name",
		pluck=True,
		for_update=True,
	)
	if not credits:
		return remaining
	for row in frappe.db.get_values(
		"Sales Invoice Item",
		{"parent": ["in", credits]},
		["sales_invoice_item", "qty", "conversion_factor"],
		as_dict=True,
		for_update=True,
	):
		if row.sales_invoice_item in remaining:
			remaining[row.sales_invoice_item] -= abs(flt(row.qty)) * (flt(row.conversion_factor) or 1)
	return remaining


@latest_committed_reads()
def save_credit_note(  # //// Neoffice — `return_note`: the return it credits, cancelled only after it
	invoice_name: str, returned_qty: dict, return_note: str | None = None
):
	invoice = frappe.get_doc("Sales Invoice", invoice_name, for_update=True)
	if invoice.docstatus != 1 or invoice.is_return:
		return
	remaining = creditable_stock(invoice)
	credit_note = make_sales_return(invoice_name)

	# ERPNext maps only the remaining creditable units. Consume the request across all invoices.
	allocated = []
	for item in credit_note.items:
		# An invoice made from a parcel only credits that parcel. Order-level invoices share the remainder.
		key = (item.so_detail, item.dn_detail) if item.dn_detail else item.so_detail
		factor = flt(item.conversion_factor) or 1
		available = remaining.get(item.sales_invoice_item, 0) / factor
		qty = min(returned_qty.get(key, 0), abs(flt(item.qty)), available)
		if qty > 0:
			item.qty = -qty
			returned_qty[key] -= qty
			remaining[item.sales_invoice_item] -= qty * factor
			allocated.append(item)
	credit_note.items = allocated
	if not credit_note.items:
		return

	# //// Neoffice — cut out below: the desk's returns window counts the same way.
	count_the_goods_alone(credit_note, invoice)
	credit_note.flags.ignore_permissions = True
	take_off_the_invoice(credit_note, invoice)  # //// Neoffice
	if return_note:
		credit_note.remarks = f"{RETURN_REMARK_PREFIX}{return_note}"  # //// Neoffice — see before_cancel
	credit_note.insert()
	credit_note.submit()
	settle(invoice_name, credit_note.name)  # //// Neoffice — the part a partly paid invoice still asks
	return credit_note


# //// Neoffice — upstream leaves the credit note with a balance of its own beside an invoice that still asks for the
# //// whole sale: the customer was asked for goods they had sent back, until somebody matched the two by hand.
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


# //// Neoffice — cut out of save_credit_note, unchanged: orders/desk_returns.py makes its credit note with it.
def count_the_goods_alone(credit_note, invoice, delivery=()):
	"""The amounts of a credit note whose lines are chosen: no shipping, and its share of the order's discount.
	//// Neoffice — `delivery`: its rows the merchant gives back too (orders/returned_delivery.py)."""
	credit_note.shipping_rule = None
	kept = {id(row) for row in delivery}  # //// Neoffice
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
	leave_the_delivery_discount(credit_note, invoice, bool(kept))  # //// Neoffice
	# //// Neoffice — upstream inserts and submits here: save_credit_note does it above.


# //// Neoffice — added: a gift card, a discount of the invoice, pays the delivery too, which is not credited: ERPNext
# //// refused the return. With a code too, it put the whole card on the first article that came back.
def leave_the_delivery_discount(credit_note, invoice, with_delivery=False):
	code = flt(invoice.get("custom_code_order_discount"))
	discount = flt(invoice.discount_amount) - code
	if discount <= 0 or not flt(invoice.total):
		return
	filters = {"return_against": invoice.name, "is_return": 1, "docstatus": 1}
	# //// Neoffice — grand_total, loyalty_amount: what went back already, for a delivery given back too.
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
	if with_delivery:  # //// Neoffice — never more money back than was paid: the card takes the rest.
		back = sum(abs(flt(row.grand_total)) - abs(flt(row.loyalty_amount)) for row in earlier)
		money = flt(invoice.grand_total) - points - back
		wanted = min(max(wanted, (worth - money) / taken - by_code), left)
	discount = max(min(wanted, worth / taken - by_code), 0)
	credit_note.discount_amount = -flt(discount, credit_note.precision("discount_amount"))
	credit_note.calculate_taxes_and_totals()
