import frappe
from bwh_payments_core.currency import to_minor_units
from bwh_payments_core.engine.payment_request import CLOSED_STATUSES
from frappe import _
from frappe.utils.data import cint, flt, fmt_money

from commera.account_papers import INVOICE  # //// Neoffice
from commera.b2b.quotes import place_quote_paid_order
from commera.checkout.placement import place_order
from commera.commera_b2b.method_rules import get_quote_total_with_fee  # //// Neoffice
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE
from commera.emails.notifications import send_payment_failed_email
from commera.gift_cards.allocations import get_amount_due
from commera.gift_cards.redemption import lock_for_placement, release_holds_for_payment_request
from commera.invoice_payments import settle_invoice  # //// Neoffice — an invoice paid from the account
from commera.platform import telemetry
from commera.platform.db import latest_committed_reads
from commera.shop_notices import (  # //// Neoffice — see get_amount_mismatch
	get_team_language,
	in_team_language,
)

# //// Neoffice — money without an order is flagged and told to the shop.
from commera.unplaced_payments import (
	FLAG,
	RETRIED_ERRORS,
	forget_queued_since,
	get_spent_elsewhere,
	queued_for_commit,  # //// Neoffice
	read_it_again,
	report_paid_cart_without_order,
	report_unplaced_payment,
)


def on_payment_request_update(doc, method=None):
	"""Turn a paid gateway request into a Sales Order, exactly once per payment."""
	try:
		send_payment_failed_email(doc)
	except Exception:
		frappe.log_error(
			title="Could not send the payment_failed email",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)
	capture_payment_failure(doc)

	if doc.status in CLOSED_STATUSES:
		release_holds_for_payment_request(doc.name)
		return

	# //// Neoffice — an invoice of the ERP paid from the account is booked on it: there is no order to place.
	if doc.status == "Paid" and doc.ref_doctype == INVOICE:
		settle_invoice(doc)
		return
	if doc.status != "Paid" or doc.ref_doctype != "Quotation":
		return
	# //// Neoffice — reported once: a flagged request is the shop's to settle (unplaced_payments.py).
	if doc.get(FLAG):
		return

	# Locked under for_update so a replayed webhook and a confirm_payment poll never place twice.
	with latest_committed_reads():
		row = frappe.db.get_value(
			"Quotation",
			doc.ref_docname,
			["docstatus", "commera_is_b2b_quote", "commera_b2b_sales_order"],
			as_dict=True,
			for_update=True,
		)
	if not row:
		report_paid_cart_without_order(doc, None)  # //// Neoffice — paid for a cart that is gone
		return
	is_quote = cint(row.commera_is_b2b_quote)
	if is_quote:
		if row.commera_b2b_sales_order or cint(row.docstatus) != 1:
			# //// Neoffice — paid twice, or no quote
			report_paid_cart_without_order(doc, cint(row.docstatus))
			return
		place = place_quote_paid_order
	else:
		if cint(row.docstatus) != 0:
			# //// Neoffice — paid twice, or no cart
			report_paid_cart_without_order(doc, cint(row.docstatus))
			return
		place = place_order

	quotation = frappe.get_doc("Quotation", doc.ref_docname)
	# //// Neoffice — money taken for another amount, or for a card or points spent since (a cart only:
	# a quote's price was agreed): flagged, not retried in silence. Upstream raises on a mismatch.
	spent_elsewhere = None if is_quote else get_spent_elsewhere(quotation)
	if reason := get_amount_mismatch(quotation, doc) or spent_elsewhere:
		report_unplaced_payment(doc, reason)
		return
	# //// Neoffice — the money is taken: an order that cannot be created is kept Paid, flagged and told to
	# the shop, where upstream let the error undo the payment's own status. An error that passes by itself is
	# retried as before. `place` is upstream's own pair of branches (a quote, else a cart).
	queued = queued_for_commit()
	frappe.db.savepoint("commera_placement")
	try:
		# //// Neoffice — the placement runs inside our savepoint: an error that cannot pass by itself is flagged, never lost.
		with lock_for_placement(quotation, payment_request=doc) as settlement:
			if not settlement.is_ready:
				return
			sales_order = place(  # //// Neoffice — a quote or a cart
				quotation,
				payment_mode=doc.gateway,
				gateway_amount=flt(doc.amount),
				gateway_reference=doc.order_ref,
				gateway_request=doc,
				# //// Neoffice — upstream settles no gift card on a quote.
				**({} if is_quote else {"tender_settlement": settlement}),
			)
	# //// Neoffice — the sweep and the webhook engine catch it, undo their rows and commit what is queued.
	except RETRIED_ERRORS as error:
		read_it_again(error, queued)
	except Exception as error:
		frappe.db.rollback(save_point="commera_placement")
		forget_queued_since(queued)  # //// Neoffice — see unplaced_payments.py
		frappe.clear_messages()
		frappe.log_error(
			title="The order of a paid cart could not be created",
			reference_doctype=doc.doctype,
			reference_name=doc.name,
		)
		reason = _(
			"The order of the cart {0} could not be created: {1}. Place it by hand or refund the payment.",
			get_team_language(),  # //// Neoffice — the shop reads it, not the buyer who paid
		)
		report_unplaced_payment(doc, reason.format(doc.ref_docname, error))
		return

	# Repointed with db_set rather than save() so this hook does not re-enter on its own write.
	doc.db_set({"ref_doctype": "Sales Order", "ref_docname": sales_order.name}, update_modified=False)


# //// Neoffice — the reason a paid amount cannot become this cart's order.
@in_team_language()  # //// Neoffice — the shop reads the reason, not the buyer who paid
def get_amount_mismatch(quotation, payment_request) -> str | None:
	try:
		validate_charged_amount_matches_cart(quotation, payment_request)
	except frappe.ValidationError as error:
		frappe.clear_last_message()
		return str(error)
	return None


def capture_payment_failure(payment_request):
	if payment_request.status != "Not Paid" or payment_request.ref_doctype != "Quotation":
		return
	before_save = payment_request.get_doc_before_save()
	if before_save and before_save.status == "Not Paid":
		return
	gateway_settings = frappe.get_cached_value(PROFILE_DOCTYPE, payment_request.gateway, "gateway_settings")
	telemetry.capture("checkout_payment_failed", {"provider": telemetry.get_provider(gateway_settings)})


def validate_charged_amount_matches_cart(quotation, payment_request):
	"""Refuse a cart that no longer costs what the gateway charged - ref_docname is a live editable draft."""
	currency = payment_request.currency_code
	validate_charged_currency_matches_cart(quotation, currency)
	# //// Neoffice — a sent quote is not re-priced: the surcharge it carries is added (method_rules).
	is_quote = cint(quotation.get("commera_is_b2b_quote"))
	cart_amount = get_quote_total_with_fee(quotation) if is_quote else get_amount_due(quotation)
	charged_amount = flt(payment_request.amount)
	# Minor units, because two float totals that render identically are routinely not `==`.
	if to_minor_units(cart_amount, currency) == to_minor_units(charged_amount, currency):
		return

	frappe.throw(
		_(
			"Order {0} now totals {1} but only {2} was collected. The order has not been placed;"
			" reconcile or refund the payment before releasing any goods."
		).format(
			quotation.name,
			fmt_money(cart_amount, currency=currency),
			fmt_money(charged_amount, currency=currency),
		),
		title=_("Paid Amount Does Not Match The Order"),
	)


def validate_charged_currency_matches_cart(quotation, currency: str):
	"""The same number in another currency is another amount."""
	if currency == quotation.currency:
		return

	frappe.throw(
		_(
			"Order {0} is priced in {1} but the payment was collected in {2}. The order has not been placed;"
			" reconcile or refund the payment before releasing any goods."
		).format(quotation.name, quotation.currency, currency),
		title=_("Paid Currency Does Not Match The Order"),
	)
