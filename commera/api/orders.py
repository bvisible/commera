# //// Neoffice — an order's payments are no longer unlinked: a cancellation is done the ERP's way.
import frappe
from frappe import _
from frappe.utils import flt

from commera import refunds, telemetry  # //// Neoffice — refunds: the ERP's way of giving money back
from commera.api.admin.fulfilment import require_payment_permission  # //// Neoffice
from commera.api.payments import system_user_session
from commera.api.shipping import get_charge_amount
from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # //// Neoffice
from commera.discounts.usage import release_discount_uses  # //// Neoffice
from commera.order_access import is_shoppers_order
from commera.plugin_events import fire_order_refunded
from commera.sdk import STORE_ORDER_TYPE  # //// Neoffice
from commera.utils import update_sales_order_ecommerce_status, validate_document_access


@frappe.whitelist()
def cancel_order(order_id: str):
	# //// Neoffice — one money or shipping gesture at a time on an order (commera/refunds.py). A stranger is
	# //// refused before they can hold it.
	if not is_shoppers_order(frappe.get_doc("Sales Order", order_id)):
		frappe.throw(_("Action not allowed"))
	with refunds.order_money_lock(order_id):
		cancel_held_order(order_id)


def cancel_held_order(order_id: str):  # //// Neoffice — upstream's cancel_order, under the order's lock
	order_doc = frappe.get_doc("Sales Order", order_id, for_update=True)
	validate_can_cancel(order_doc)
	refunds.require_no_loose_money(order_doc)  # //// Neoffice — money that may be this order's is tied first

	cancelling = False
	try:
		# //// Neoffice — the money that came in goes back. An invoiced order is undone by a credit note, never by
		# //// cancelling its invoice: ERPNext keeps both and the order is closed (commera/refunds.py).
		money = get_refund_plan(order_id) if get_refund_status(order_id)["can_refund"] else None
		invoiced = bool(refunds.get_invoices(order_id))
		# //// Neoffice — who may give an order's money back.
		desk = order_doc.order_type != STORE_ORDER_TYPE or frappe.has_permission("Sales Order", "create")
		if (money or invoiced) and desk:
			# A desk order's money and books are not its author's to give back, and staff who write orders
			# could give theirs the shop's type.
			require_payment_permission(order_id)
		if invoiced:
			with system_user_session():
				refunds.set_money_against_invoices(
					order_id
				)  # //// Neoffice — the money on its invoices first
				refunds.require_whole_credit(order_id)
			money = limit_to_credit(order_id, money)
			cancelling = True
			# An app that refuses a cancellation is asked before any money moves.
			order_doc.run_method("before_cancel")
			cancel_by_credit_note(order_doc, money)
			return

		provider_refund = None
		if money:
			provider_refund, order_doc = ask_the_provider_for_a_cancel(order_doc, money)  # //// Neoffice

		order_doc.flags.ignore_permissions = True
		cancelling = True
		# Ownership is checked above. ERPNext's get_item_details checks Item permission directly on
		# submit, which a shopper lacks and ignore_permissions does not reach.
		with system_user_session():
			refunds.note_freed_money(order_id)  # //// Neoffice — what the cancel detaches stays this order's
			order_doc.flags.commera_cancel = True  # //// Neoffice — voids its Payment Request
			if order_doc.docstatus == 1:
				order_doc.cancel()
			elif order_doc.docstatus == 0:
				order_doc.submit()
				order_doc.reload()
				order_doc.cancel()
		cancelling = False
		# The on_cancel hook only enqueues this, so the page would reload onto the old status.
		update_sales_order_ecommerce_status(order_id)

		# //// Neoffice — what a provider gave back is booked as paid out at once. Money nobody has sent back (a
		# //// transfer, cash) stays this order's, for the merchant to give back once it is sent: unless the cancel
		# //// took a part of it out of the order's reach (a transfer that paid several orders).
		if money and (provider_refund or not keeps_its_money(order_id, money)):
			submit_refund_payment_entry(order_id, *money, provider_refund)
	except Exception as error:
		# A refusal from the order's own cancel (an app's before_cancel) is meant for the user, not a bug.
		if not (cancelling and isinstance(error, frappe.ValidationError)):
			frappe.log_error(
				title="Order cancellation failed", reference_doctype="Sales Order", reference_name=order_id
			)
		raise


# //// Neoffice — the cancelled order still finds all the money it was to give back. A transfer that paid several
# //// orders is detached from it by the cancel, wholly or in part: the merchant could not find that money after.
def keeps_its_money(order_id: str, money: tuple) -> bool:
	status = get_refund_status(order_id)
	return bool(status["can_refund"]) and flt(status["refundable_amount"] - money[1], 2) >= -refunds.CENT


# //// Neoffice — the provider takes seconds and its call commits, releasing the order's row: the order's money
# //// lock keeps every other gesture out meanwhile, then the row is locked again.
def ask_the_provider_for_a_cancel(order_doc, money: tuple) -> tuple:
	provider_refund = refunds.ask_the_provider(order_doc.name, *money)
	locked = frappe.get_doc("Sales Order", order_doc.name, for_update=True)
	validate_can_cancel(locked)
	return provider_refund, locked


# //// Neoffice — no more goes back than the order's credit notes can owe: a note already paid back stays so.
def limit_to_credit(order_id: str, money: tuple | None) -> tuple | None:
	if not money:
		return None
	capture, amount = money
	with system_user_session():
		amount = min(amount, refunds.get_credit_to_give(order_id))
	return (capture, amount) if amount > refunds.CENT else None


# //// Neoffice — an invoiced order keeps its invoice: a credit note, the money back, the order closed.
def cancel_by_credit_note(order_doc, money: tuple | None):
	order_id = order_doc.name
	provider_refund = None
	if money:
		provider_refund, order_doc = ask_the_provider_for_a_cancel(order_doc, money)

	with system_user_session():
		refunds.credit_the_rest(order_id)
	# //// Neoffice — the credit note waits for the money that nobody has sent back: a provider's is booked at once.
	if provider_refund:
		submit_refund_payment_entry(order_id, *money, provider_refund)
	with system_user_session():
		refunds.void_payment_requests(order_id)  # //// Neoffice
		refunds.close_order(order_doc)
		# //// Neoffice — the order is closed, not cancelled: no hook gives its discount codes back.
		release_discount_uses(order_doc)
	update_sales_order_ecommerce_status(order_id)


def resolve_refund_amount(refundable_amount: float, amount: float | None) -> float:
	"""Clamp a requested refund to what the order still owes back. Only `None` means "the balance":
	a non-numeric post coerces to 0, and `or` would read that as unspecified and pay out the max."""
	precision = frappe.get_precision("Payment Entry", "paid_amount")
	refundable_amount = flt(refundable_amount, precision)
	refund_amount = refundable_amount if amount is None else flt(amount, precision)

	if refund_amount <= 0 or refund_amount > refundable_amount:
		frappe.throw(_("Refund amount must be between 0 and {0}.").format(refundable_amount))

	return refund_amount


def make_refund_payment_entry(order_id: str, amount: float | None = None) -> str:
	"""Submit the Payment Entry that reverses a paid order. Callers must authorize access first."""
	# Without this lock two concurrent refunds both see the pre-refund balance and both pay out.
	# //// Neoffice — the lock a cancel and a shipment take too, held until the books are committed.
	with refunds.order_money_lock(order_id):
		return build_refund_payment_entry(order_id, amount)


def build_refund_payment_entry(order_id: str, amount: float | None = None) -> str:
	"""The refund itself. Call make_refund_payment_entry, which holds the lock around this."""
	# //// Neoffice — on an invoiced order the money goes back against a credit note (commera/refunds.py): a
	# //// full refund makes it, a part of the money needs the merchant's. The provider is asked before anything is
	# //// written, and only once what it would pay is known to be bookable.
	refunds.require_no_loose_money(frappe.get_doc("Sales Order", order_id))  # //// Neoffice — tied first
	capture, refund_amount = get_refund_plan(order_id, amount)
	full = is_full_refund(order_id, refund_amount, capture)
	if refunds.get_invoices(order_id):
		with system_user_session():
			refunds.set_money_against_invoices(order_id)  # //// Neoffice
			refunds.require_credit(order_id, refund_amount, full)
			# //// Neoffice — a few cents of rounding stay with the order: the provider gets what gets booked.
			refund_amount = min(refund_amount, refunds.get_credit_to_give(order_id, full))
	provider_refund = refunds.ask_the_provider(order_id, capture, refund_amount)  # //// Neoffice
	# //// Neoffice — a refund the provider has not confirmed is booked once it is: the money may still not leave.
	if provider_refund and provider_refund.status != "Processed":
		frappe.throw(refunds.not_confirmed_yet())
	return submit_refund_payment_entry(order_id, capture, refund_amount, provider_refund, full)


# //// Neoffice
def is_full_refund(order_id: str, amount: float, capture) -> bool:
	"""All the money the order was to bring in goes back."""
	status = get_refund_status(order_id)
	order = frappe.get_doc("Sales Order", order_id)  # //// Neoffice
	to_bring_in = get_charge_amount(order) * get_books_rate(order, capture.paid_from_account_currency)
	return (
		flt(status["refundable_amount"] - amount, 2) <= 0
		and flt(to_bring_in - status["amount_refunded"] - amount, 2) <= refunds.TOLERANCE  # //// Neoffice
	)


# //// Neoffice — the books hold a foreign order in their own currency: money is compared in that one.
def get_books_rate(order, books_currency: str) -> float:
	return 1.0 if books_currency == order.currency else flt(order.conversion_rate)


def get_refund_plan(order_id: str, amount: float | None = None) -> tuple:
	refund_status = get_refund_status(order_id)
	if not refund_status.get("can_refund"):
		frappe.throw(_("This order cannot be refunded."))

	refund_amount = resolve_refund_amount(refund_status["refundable_amount"], amount)

	payments = get_order_payments(order_id)
	if not payments:
		frappe.throw(_("No Payment Entry found for this Sales Order."))

	payment_entry_doc = frappe.get_doc("Payment Entry", payments[0].name)

	# ponytail: single-currency refunds only, revisit when a gateway settles in another currency.
	# The reversal swaps the accounts, so equal currencies are what makes received == paid below.
	if payment_entry_doc.paid_from_account_currency != payment_entry_doc.paid_to_account_currency:
		frappe.throw(_("This payment crossed currencies; refund it from the accounts desk instead."))

	return payment_entry_doc, refund_amount


# //// Neoffice — the refund as ERPNext books it: against the order's credit notes when it was invoiced.
def submit_refund_payment_entry(
	order_id: str,
	payment_entry_doc,
	refund_amount: float,
	provider_refund=None,
	full: bool = False,
) -> str | None:
	# //// Neoffice — nothing is booked while the provider has not confirmed: the merchant books it then.
	if provider_refund and provider_refund.status != "Processed":
		frappe.msgprint(refunds.not_confirmed_yet())
		return None

	with system_user_session():
		# //// Neoffice — an invoiced order's money goes back against its credit notes.
		if refunds.get_invoices(order_id):
			if full:
				refunds.credit_the_rest(order_id)
			new_payment_entry = refunds.pay_credit_notes(order_id, payment_entry_doc, refund_amount)
			if not new_payment_entry:  # //// Neoffice — never a bare refund on an invoiced order
				refunds.throw_credit_note_needed(order_id)
		else:
			# No invoice: the money was an advance on the order, and goes back as one.
			new_payment_entry = frappe.get_doc(
				{
					"doctype": "Payment Entry",
					"payment_type": "Pay",
					"mode_of_payment": payment_entry_doc.mode_of_payment,
					"party_type": payment_entry_doc.party_type,
					"party": payment_entry_doc.party,
					"company": payment_entry_doc.company,
					"paid_from": payment_entry_doc.paid_to,
					"paid_to": payment_entry_doc.paid_from,
					"paid_amount": refund_amount,
					# validate_mandatory() runs before set_amounts(), so set_received_amount() never gets
					# to derive this and the entry cannot insert. Equal currencies make the two the same.
					"received_amount": refund_amount,
					"reference_no": payment_entry_doc.reference_no,
					"reference_date": frappe.utils.nowdate(),
					"remarks": f"Refund for Sales Order {order_id}",
				}
			)
		new_payment_entry.set(SALES_ORDER_FIELD, order_id)  # //// Neoffice — which order it was for
		new_payment_entry.insert(ignore_permissions=True)
		# //// Neoffice — the provider already gave the money back: the entry's own hook must not ask again.
		if provider_refund:
			provider_refund.db_set("payment_entry", new_payment_entry.name)
		new_payment_entry.submit()

	# Fired here too: an entry that pays no invoice does not lead the Payment Entry hook to the order.
	order = frappe.db.get_value(
		"Sales Order", order_id, ["name", "currency", "conversion_rate"], as_dict=True
	)
	order.refunded_amount = new_payment_entry.received_amount
	fire_order_refunded(new_payment_entry, [order])
	telemetry.capture("refund_issued")
	return new_payment_entry.name


@frappe.whitelist()
def create_refund_payment_entry(order_id: str, amount: float | None = None) -> str:
	"""Refund an order from the Sales Order form. Staff only."""
	# The Desk dialog's bound is browser-side only; make_refund_payment_entry clamps for real.
	# //// Neoffice — writing the order was enough to pay its money back: the right that records money is asked.
	require_payment_permission(order_id)

	return make_refund_payment_entry(order_id, amount)


def validate_can_cancel(order_doc):
	if order_doc.docstatus > 1:
		frappe.throw(_("Order already cancelled!"))

	# //// Neoffice — an invoiced order is closed rather than cancelled: a second cancel would credit it again.
	if order_doc.status == "Closed" or order_doc.custom_ecommerce_status == "Cancelled":
		frappe.throw(_("Order already closed!"))

	if order_doc.status == "To Bill":
		frappe.throw(_("Order already shipped!"))

	if order_doc.status == "Completed":
		frappe.throw(_("Order already delivered!"))

	# Locking reads: under REPEATABLE READ a plain read can miss one committed while the order lock waited.
	live = {"against_sales_order": order_doc.name, "docstatus": ["<", 2]}
	if frappe.db.get_value("Delivery Note Item", live, "name", for_update=True):
		frappe.throw(_("This order is already being prepared for shipment."))

	# A carrier booking made straight from the order, with no Delivery Note, would stay live.
	if frappe.db.get_value(
		"Shipment", {"custom_sales_order": order_doc.name, "docstatus": ["<", 2]}, "name", for_update=True
	):
		frappe.throw(_("This order is already being prepared for shipment."))

	if not is_shoppers_order(order_doc):
		frappe.throw(_("Action not allowed"))


def get_order_payments(order_id: str | int) -> list:
	"""Submitted captures for one order, oldest first. Checkout books the payment against the Sales Invoice
	raised from the order, while a Desk advance references the Sales Order itself - both count."""
	invoice_names = set(
		frappe.get_all(
			"Sales Invoice Item",
			filters={"sales_order": order_id, "docstatus": 1},
			pluck="parent",
		)
	)

	reference_filters = [{"reference_doctype": "Sales Order", "reference_name": order_id}]
	if invoice_names:
		reference_filters.append(
			{"reference_doctype": "Sales Invoice", "reference_name": ["in", sorted(invoice_names)]}
		)

	payment_entry_names = set()
	for filters in reference_filters:
		payment_entry_names.update(frappe.get_all("Payment Entry Reference", filters=filters, pluck="parent"))

	# //// Neoffice — a payment booked for the order stays its money once ERPNext detaches it.
	booked = {refunds.SALES_ORDER_FIELD: order_id, "payment_type": "Receive", "docstatus": 1}
	payment_entry_names.update(frappe.get_all("Payment Entry", filters=booked, pluck="name"))

	if not payment_entry_names:
		return []

	return frappe.get_all(
		"Payment Entry",
		filters={
			"name": ["in", sorted(payment_entry_names)],
			"payment_type": "Receive",
			"docstatus": 1,
		},
		fields=[
			"name",
			"paid_amount",
			"unallocated_amount",  # //// Neoffice — what ERPNext detached
			refunds.SALES_ORDER_FIELD,  # //// Neoffice
			"reference_no",
			"mode_of_payment",
			"party_type",
			"party",
			"company",
		],
		# Ordered so a second gateway attempt cannot change which entry a refund is modelled on.
		order_by="creation asc",
	)


def get_refund_refusal(order, reason: str, total_refunded: float = 0.0) -> dict:
	"""Carries the same keys as a refundable order, so callers never branch on which shape they got."""
	return {
		"can_refund": False,
		"reason": reason,
		"currency": order.currency,
		"only_charges": False,
		"amount_refunded": total_refunded,
		"refundable_amount": 0.0,
	}


def get_refund_status(order_id: str | int) -> dict:
	"""Refund math for one order. Callers must authorize access first."""
	order = frappe.get_doc("Sales Order", order_id)
	payments = get_order_payments(order_id)
	if not payments and order.custom_ecommerce_payment_mode == "COD":
		return get_refund_refusal(
			# //// Neoffice — delivery no longer books the money.
			order,
			_(
				"This order is paid on delivery: once delivered, it can be refunded when its payment is recorded."
			),
		)
	if not payments:
		return get_refund_refusal(order, _("No payment has been captured for this order yet."))

	# //// Neoffice — what came in bounds what may go back, whatever the order is worth; a payment for several
	# //// orders gives each its share only.
	books = frappe.db.get_value("Payment Entry", payments[0].name, "paid_from_account_currency")
	worth = get_charge_amount(order) * get_books_rate(order, books)  # //// Neoffice
	received = refunds.get_received_amount(order_id, payments, worth)
	total_refunded = refunds.get_refunded_amount(order_id, payments)

	if total_refunded >= received:  # //// Neoffice — received money, not the order's total
		refusal = get_refund_refusal(
			order, _("This order has already been refunded in full."), total_refunded
		)
		return {**refusal, "currency": books}  # //// Neoffice — the amounts are the books'

	only_charges = total_refunded >= order.net_total * get_books_rate(order, books)  # //// Neoffice
	refundable_amount = flt(received - total_refunded, 2)  # //// Neoffice

	# //// Neoffice — a cancelled or closed order offers what its credit notes owe, nothing more: on an invoice
	# //// shared with another order, a part of the money received is that other order's. The screens, the desk
	# //// and the refund itself read this one number.
	if refunds.get_invoices(order_id) and (order.status == "Closed" or refunds.is_cancelled(order)):
		with system_user_session():
			refundable_amount = min(refundable_amount, refunds.get_credit_to_give(order_id))
		if refundable_amount <= refunds.CENT:
			refusal = get_refund_refusal(
				order, _("This order has already been refunded in full."), total_refunded
			)
			return {**refusal, "currency": books}

	return {
		"can_refund": True,
		"reason": None,
		"currency": books,  # //// Neoffice — the currency the money came into the books in
		"only_charges": only_charges,
		"amount_refunded": total_refunded,
		"refundable_amount": refundable_amount,
	}


@frappe.whitelist()
def get_sales_order_refund_status(order_id: str):
	validate_document_access("Sales Order", order_id)
	return get_refund_status(order_id)
