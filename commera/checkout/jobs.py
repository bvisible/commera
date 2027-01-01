import frappe
from frappe.utils import add_to_date, now_datetime

from commera.analytics import carts as cart_records  # //// Neoffice — see delete_old_draft_quotations
from commera.commera_swiss_payments.bridge import get_paid_after_closing  # //// Neoffice
from commera.unplaced_payments import undo_to  # //// Neoffice


def delete_old_draft_quotations():
	cutoff_time = add_to_date(now_datetime(), hours=-6)

	old_drafts = frappe.get_all(
		"Quotation",
		filters={
			"docstatus": 0,
			"creation": ("<", cutoff_time),
			"order_type": "Shopping Cart",
		},
		pluck="name",
	)
	# A cart with a payment still open is where sync_pending_gateway_payments places the order: keep it
	# until that payment settles, however old the cart itself is.
	paying = set(
		frappe.get_all(
			"Gateway Payment Request",
			# //// Neoffice — Paid on a cart is money without an order: its cart is kept too.
			filters={
				"ref_doctype": "Quotation",
				"ref_docname": ("in", old_drafts),
				"status": ("in", ("Pending", "Paid")),
			},
			pluck="ref_docname",
		)
		if old_drafts
		else ()
	)
	for quotation in old_drafts:
		if quotation in paying:
			continue
		try:
			former = cart_records.get_former_cart(quotation)  # //// Neoffice — the former carts still count
			frappe.delete_doc("Quotation", quotation)
			cart_records.keep_former_cart(quotation, former)  # //// Neoffice
		except Exception as e:
			# //// Neoffice — upstream's title holds the reason: past 140 characters it is refused, and the job stops there.
			frappe.log_error(title="Error in deleting an old draft cart", message=f"{quotation}: {e}")


# //// Neoffice — the window is a parameter: the daily run below asks about older payments.
def sync_pending_gateway_payments(oldest_hours: int = 6, newest_minutes: int = 10):
	"""Settle checkouts the shopper's browser never confirmed, so captured money always reaches an order."""
	# //// Neoffice — past six hours the daily run below still asks, for a week; then it is manual.
	# delete_old_draft_quotations keeps the draft cart of a Pending request, so it can still be ordered.
	now = now_datetime()
	# Upper bound skips requests too new to have settled - the shopper is likely still on the gateway.
	# //// Neoffice — the two limits are parameters, see above
	window = ("between", [add_to_date(now, hours=-oldest_hours), add_to_date(now, minutes=-newest_minutes)])
	# Oldest money first: those are the requests closest to losing the draft cart they point at.
	pending_requests = frappe.get_all(
		"Gateway Payment Request",
		filters={"status": "Pending", "creation": window},
		order_by="creation asc",
		pluck="name",
	)
	for payment_request in pending_requests:
		sweep_payment_request(payment_request, "sync_status")

	# An unconfirmed request expired while the gateway still said processing; it may settle later.
	unconfirmed_requests = frappe.get_all(
		"Gateway Payment Request",
		filters={"status": "Expired", "status_reason_code": "unconfirmed", "creation": window},
		pluck="name",
	)
	for payment_request in unconfirmed_requests:
		sweep_payment_request(payment_request, "record_late_payment")

	# //// Neoffice — paid at the provider after the request closed (a second card after a refused one).
	for payment_request in get_paid_after_closing(window):
		sweep_payment_request(payment_request, "take_late_payment")


def sweep_payment_request(payment_request: str, method: str):
	# Savepoint, not a bare rollback: a full rollback would discard every order the sweep already placed.
	savepoint = f"sweep_{payment_request}"
	try:
		frappe.db.savepoint(savepoint)
		getattr(frappe.get_doc("Gateway Payment Request", payment_request), method)()
		frappe.db.commit()
	except Exception:
		undo_to(savepoint)  # //// Neoffice — it may be gone, and the payments after this one waited an hour
		frappe.log_error(
			title="Pending gateway payment sweep failed",
			reference_doctype="Gateway Payment Request",
			reference_name=payment_request,
		)
		frappe.db.commit()


# //// Neoffice — a payment confirmed after six hours (TWINT, bank transfer) is still ordered, for a week.
def sync_late_gateway_payments():
	sync_pending_gateway_payments(oldest_hours=7 * 24, newest_minutes=6 * 60)
