# //// Neoffice — added file (no upstream equivalent): an invoice of the ERP paid from the shop's account.
"""The amount is the ERP's, read under the invoice's lock when the payment opens, never the browser's. Money received
is always booked: on the invoice while it is owed, else as an advance. What the ERP refuses is told to the shop."""

from urllib.parse import urlencode

import frappe
from bwh_payments_core.engine.payment_request import CLOSED_STATUSES
from frappe import _
from frappe.utils import add_days, now_datetime, validate_email_address
from frappe.utils.data import cint, cstr, flt

from commera import shop
from commera.account_papers import (
	CENT,
	INVOICE,
	get_amount_due,
	get_pdf_url,
	is_past,
	require_own_paper,
)
from commera.buyer_standing import ask_if_frozen_or_disabled
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.neo_payments import ask_again
from commera.checkout.payments import sync_pending_request
from commera.checkout.refusals import CheckoutPriceChangedError
from commera.checkout.session import get_current_cart_payment_requests
from commera.commera_b2b.method_rules import MIN_AGE_FIELD, TERMS_FIELD, is_offered
from commera.commera_b2b.offline import PICKUP, get_method_name, get_method_settings, is_offline
from commera.commera_payment_gateways.connectors import (
	get_payment_modes_for_currency,
	is_phone_collected,
	resolve_payment_mode,
)
from commera.commera_payment_gateways.shopper_payment import PAID_STATUSES
from commera.commera_swiss_payments.actions import (
	describe_action,
	get_connector_settings,
	open_provider_fields,
	page_draws_forms,
	payment_label,
)
from commera.commera_swiss_payments.twint_account import paid_to
from commera.events.outbox import fire_event
from commera.localization import url
from commera.localization.formatter import Formatter
from commera.neo_order_access import read_exchange_invoices
from commera.orders.early_discount import read_taken
from commera.orders.invoicing import create_payment_entry, get_order_due
from commera.orders.neo_payments import read_taken_off
from commera.orders.payment_modes import create_advance_entry
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.platform.store_config import get_store_company
from commera.sdk import STORE_ORDER_TYPE
from commera.sdk.format import money
from commera.shop_notices import in_team_language
from commera.unplaced_payments import (
	FLAG,
	REQUEST_DOCTYPE,
	RETRIED_ERRORS,
	forget_queued_since,
	is_booked,
	queued_for_commit,
	read_it_again,
	report_unplaced_payment,
	tell_the_shop,
)
from commera.webshop_catalog import takeover

PAGE = "/account/invoices/pay"
# A closed request is asked about again for as long as the daily sweep does (jobs.py).
ASKED_AGAIN_DAYS = 7


def get_pay_url(name: str, reference_id: str | None = None) -> str:
	query = {"id": name} | ({"reference_id": reference_id} if reference_id else {})
	return f"{url(PAGE)}?{urlencode(query)}"


# -- what can be paid, and by what -----------------------------------------------------------------------


def is_payable(invoice) -> bool:
	"""Submitted, not a credit note, and still owed: a deposit already received is taken off what is asked."""
	return cint(invoice.docstatus) == 1 and not cint(invoice.is_return) and get_amount_due(invoice) > CENT


def get_credited(invoices: list[str], *, for_update: bool = False) -> set[str]:
	"""The invoices with a credit note the office has not matched yet: ERPNext still says the whole amount is owed. The
	shop first takes the note off, or the customer would pay for what was given back."""
	noted = {note.return_against for note in read_open_credits(invoices, for_update=for_update)}
	return noted | set(read_exchange_invoices(invoices))


def read_open_credits(invoices: list[str], *, for_update: bool = False) -> list:
	if not invoices:
		return []
	note = {
		"docstatus": 1,
		"is_return": 1,
		"outstanding_amount": ["<", -CENT],
		"return_against": ["in", invoices],
	}
	fields = [
		"name",
		"return_against",
		"outstanding_amount",
		"currency",
		"conversion_rate",
		"party_account_currency",
	]
	# Locked, a note that another request has just submitted is read too.
	return frappe.db.get_values(INVOICE, note, fields, as_dict=True, for_update=for_update)


def get_overdue(invoices: list) -> set[str]:
	"""Of these invoices, the ones still asked for past their due date. Not one paid on delivery, nor in store while its
	goods wait there: that day is the buyer's. Nor one the buyer has paid, or is credited, before the books say so."""
	late = [row.name for row in invoices if is_payable(row) and is_past(row.due_date)]
	if not late:
		return set()
	line, order = frappe.qb.DocType(f"{INVOICE} Item"), frappe.qb.DocType("Sales Order")
	mode = order.custom_ecommerce_payment_mode
	on_delivery = (
		frappe.qb.from_(line)
		.join(order)
		.on(order.name == line.sales_order)
		.select(line.parent)
		.where(line.parent.isin(late))
		.where((mode == COD_PAYMENT_MODE) | ((mode == PICKUP) & (order.per_delivered < 100)))
		# An order of the office carries that mode by default (order_access.set_default_payment_mode).
		.where(order.order_type == STORE_ORDER_TYPE)
	).run(pluck=True)
	return set(late) - set(on_delivery) - get_credited(late) - get_unbooked(late)


def get_methods(invoice) -> list[str]:
	"""The online methods of the checkout that take this invoice. Not one that asks a birth date, terms of its own or a
	phone number: this page asks for none."""
	if not takes_a_receipt(invoice):
		return []
	# What the checkout's rules read on a cart.
	cart = frappe._dict(
		company=invoice.company,
		currency=invoice.currency,
		quotation_to="Customer",
		party_name=invoice.customer,
		**{shop.STAMP_FIELD: invoice.get(shop.STAMP_FIELD)},
	)
	with paid_to(invoice.company):
		return [
			method
			for method in get_payment_modes_for_currency(invoice.currency)
			if not is_offline(method)
			and not is_phone_collected(method)
			and not asks_the_buyer(method)
			and collects_for(invoice.company, method)
			and is_offered(cart, method)
		]


def takes_a_receipt(invoice) -> bool:
	"""ERPNext's rule on a frozen or disabled customer, asked as who books the receipt: refused, the money would wait
	to be entered by hand."""
	try:
		with system_user_session():
			ask_if_frozen_or_disabled(invoice.customer, invoice.company)
	except frappe.ValidationError:
		frappe.clear_last_message()
		return False
	return True


def asks_the_buyer(method: str) -> bool:
	settings = get_method_settings(method)
	return bool(settings) and bool(
		cint(settings.get(MIN_AGE_FIELD)) or cstr(settings.get(TERMS_FIELD)).strip()
	)


def collects_for(company: str, method: str) -> bool:
	"""A gateway pays the company of its contract, the shop's. Another company of the same site collects by it only on a
	contract of its own, and where the ERP says on which account to book the money: that one alone, a till is enough
	to fill it. ERPNext books nothing on a mode of payment switched off."""
	if not frappe.db.exists("Mode of Payment", {"name": method, "enabled": 1}):
		return False
	if company == get_store_company():
		return True
	account = {"parent": method, "company": company, "default_account": ["is", "set"]}
	if not frappe.db.exists("Mode of Payment Account", account):
		return False
	pays_company = getattr(get_connector_settings(method), "pays_company", None)
	return bool(pays_company) and pays_company(company)


def get_pay_urls(invoices: list) -> dict[str, str]:
	"""The page that pays each invoice still owed, where the shop has a way to take it online."""
	offered, urls = {}, {}
	invoices = [invoice for invoice in invoices if is_payable(invoice)]
	names = [invoice.name for invoice in invoices]
	held = get_unbooked(names) | get_credited(names)
	for invoice in invoices:
		if invoice.name in held:
			continue
		buyer = (invoice.customer, invoice.company, invoice.currency, invoice.get(shop.STAMP_FIELD))
		if buyer not in offered:
			offered[buyer] = bool(get_methods(invoice))
		if offered[buyer]:
			urls[invoice.name] = get_pay_url(invoice.name)
	return urls


def describe_invoice(name: str) -> dict:
	"""What the page shows of the account's own invoice, read again after each payment."""
	require_own_paper(INVOICE, name)
	invoice = frappe.get_doc(INVOICE, name)
	formatter = Formatter.current()
	payable = is_payable(invoice)
	# Given back to the former shop, this one shows its buyers their papers and opens no payment.
	takes_money = payable and not takeover.is_serving()
	unbooked = payable and bool(get_unbooked([name]))
	credited = payable and bool(get_credited([name]))
	overdue = bool(get_overdue([invoice]))
	due = get_amount_due(invoice) if payable else 0.0
	taken_off = flt(read_taken_off([name], own=True).get(name), 2)
	discount = flt(read_taken([name]).get(name), 2)
	total = flt(invoice.rounded_total) or flt(invoice.grand_total)
	return {
		"name": invoice.name,
		"date": formatter.date(invoice.posting_date),
		"due_by": formatter.date(invoice.due_date) if overdue or not is_past(invoice.due_date) else "",
		"is_overdue": overdue,
		"is_credit_note": bool(cint(invoice.is_return)),
		"currency": invoice.currency,
		"total": abs(total),
		"paid": max(flt(total - due - taken_off - discount, 2), 0.0),
		"discount": discount,
		"credited_off": taken_off,
		"due": due,
		"is_payable": payable,
		"is_unbooked": unbooked,
		"is_credited": credited,
		"payment_methods": [
			{"id": method, "title": get_method_name(method)} for method in get_methods(invoice)
		]
		if takes_money and not unbooked and not credited
		else [],
		"pdf_url": get_pdf_url(INVOICE, invoice.name),
	}


# -- opening a payment -----------------------------------------------------------------------------------


def start_payment(
	name: str, payment_method: str, expected_total: float, draws_payment_form: bool = False
) -> dict:
	"""Opens a payment of what is left on the invoice. `expected_total` is the amount the buyer was shown: another
	one is told before anything is charged."""
	require_own_paper(INVOICE, name)
	requests = lock_open_requests(name)
	invoice = lock_invoice(name)
	refuse_a_second_payment(name, requests)
	if not is_payable(invoice):
		frappe.throw(_("This invoice has nothing left to pay."), CheckoutPriceChangedError)
	with latest_committed_reads():
		if get_credited([name], for_update=True):
			frappe.throw(
				_(
					"A credit note is still to be taken off this invoice. Open it again later to pay the rest."
				),
				CheckoutPriceChangedError,
			)
	method = resolve_payment_mode(payment_method)
	if method not in get_methods(invoice):
		frappe.throw(_("This payment method is not available for this invoice."))
	due = get_amount_due(invoice)
	if flt(expected_total, 2) != due:
		frappe.throw(
			_("{0} is now left to pay on this invoice. Check the amount, then pay.").format(
				money(due, invoice.currency)
			),
			CheckoutPriceChangedError,
		)
	request = release(requests, method, due)
	with page_draws_forms(draws_payment_form), payment_label(_("Invoice {0}").format(name)):
		request = request or open_request(invoice, method, due)
		return {
			"redirect_url": request.order_url,
			"reference_id": request.name,
			"embed": None,
			**describe_action(request, draws_payment_form),
		}


def lock_open_requests(name: str) -> list:
	"""The payments of this invoice that wait, that took money nothing shows yet, or that closed without money a
	short while ago: their provider may have taken it since."""
	mine = {"ref_doctype": INVOICE, "ref_docname": name}
	names = frappe.get_all(REQUEST_DOCTYPE, {**mine, "status": ["in", ["Pending", "Paid"]]}, pluck="name")
	since = add_days(now_datetime(), -ASKED_AGAIN_DAYS)
	closed = {**mine, "status": ["in", ["Not Paid", "Expired"]], "creation": [">", since]}
	names += frappe.get_all(REQUEST_DOCTYPE, closed, pluck="name")
	with latest_committed_reads():
		return [frappe.get_doc(REQUEST_DOCTYPE, request, for_update=True) for request in sorted(names)]


def lock_invoice(name: str):
	"""The orders it bills are locked first, as every other payment locks them (orders/invoicing.py)."""
	billed = {"parent": name, "parenttype": INVOICE, "sales_order": ["is", "set"]}
	with latest_committed_reads():
		for order in sorted(set(frappe.get_all(f"{INVOICE} Item", billed, pluck="sales_order"))):
			frappe.db.get_value("Sales Order", order, "name", for_update=True)
		return frappe.get_doc(INVOICE, name, for_update=True)


def refuse_a_second_payment(name: str, requests: list):
	"""Under the invoice's lock. A payment opened by another window since this one began is read on a connection of
	its own; one that took money the books do not show yet waits for the shop."""
	known = {request.name for request in requests}
	others = [*requests, *get_current_cart_payment_requests(name, INVOICE)]
	if get_unbooked([name]) or any(other.status == "Paid" and not is_booked(other) for other in others):
		frappe.throw(
			_(
				"We have received a payment for this invoice and are recording it. Please do not pay again:"
				" we will contact you if we need anything."
			)
		)
	if any(other.status == "Pending" and other.name not in known for other in others):
		frappe.throw(_("A payment of this invoice has just been opened. Try again in a moment."))


def get_unbooked(invoices: list[str]) -> set[str]:
	"""The invoices with money the books do not show: refused by the ERP, or its receipt cancelled by the shop."""
	if not invoices:
		return set()
	request = frappe.qb.DocType(REQUEST_DOCTYPE)
	paid = frappe.qb.from_(request).where(request.status == "Paid")
	on_invoice = paid.select(request.ref_docname.as_("invoice"), request.order_ref).where(
		(request.ref_doctype == INVOICE) & request.ref_docname.isin(invoices)
	)
	# An invoice of a shop order: its payment points at the order (follow_the_order), its receipt at the invoice.
	line = frappe.qb.DocType("Payment Entry Reference")
	on_receipt = (
		paid.join(line)
		.on(line.parent == request.capture_payment_entry)
		.select(line.reference_name.as_("invoice"), request.order_ref)
		.where((line.reference_doctype == INVOICE) & line.reference_name.isin(invoices))
	)
	found = [*on_invoice.run(as_dict=True), *on_receipt.run(as_dict=True)]
	return {row.invoice for row in found if not is_booked(row)}


def release(requests: list, method: str, due: float):
	"""One open payment per invoice: the one left open is closed at the provider before another starts. One its
	provider does not close (Wallee) is given back to whoever pays the same way again."""
	kept = None
	for request in requests:
		if request.status == "Paid":
			continue
		if request.status in CLOSED_STATUSES:
			answer = ask_again(request)
			if is_unconfirmed(request, answer):
				frappe.throw(
					_("Your payment by {0} is still being confirmed. Please do not pay again.").format(
						get_method_name(request.gateway)
					)
				)
		elif not request.release_if_unpaid() and request.status == "Pending":
			if (request.gateway, flt(request.amount, 2)) != (method, due):
				frappe.throw(
					_(
						"A payment by {0} is already open on this invoice. Choose it again to finish it, or try"
						" again later."
					).format(get_method_name(request.gateway))
				)
			kept = request
		if request.status == "Paid":
			# Its receipt was booked while we asked: it is kept past the refusal below.
			frappe.db.commit()  # nosemgrep: frappe-manual-commit
			frappe.throw(
				_("Your payment has just arrived. Please do not pay again."), CheckoutPriceChangedError
			)
	return kept


def is_unconfirmed(request, answer: str | None) -> bool:
	"""The provider took the order and has not said yet, hours later, whether it is paid (PayPal)."""
	expired = request.status == "Expired" and request.status_reason_code == "unconfirmed"
	return expired and answer not in CLOSED_STATUSES


def open_fields(name: str, payment_method: str) -> dict | None:
	"""The fields a provider draws before there is a payment (commera_swiss_payments/actions.py, open_provider_fields)."""
	require_own_paper(INVOICE, name)
	invoice = frappe.get_doc(INVOICE, name)
	method = resolve_payment_mode(payment_method)
	if not is_payable(invoice) or method not in get_methods(invoice):
		return None
	return open_provider_fields(describe_payment(invoice, method, get_amount_due(invoice)))


def open_request(invoice, method: str, amount: float):
	# Named here: the page the buyer comes back to is asked for with the payment itself.
	name = frappe.generate_hash(length=10)
	return frappe.get_doc(
		{
			"doctype": REQUEST_DOCTYPE,
			"redirect_to": get_pay_url(invoice.name, name),
			**describe_payment(invoice, method, amount),
		}
	).insert(ignore_permissions=True, set_name=name)


def describe_payment(invoice, method: str, amount: float) -> dict:
	address = invoice.customer_address
	return {
		"gateway": method,
		"amount": amount,
		"currency_code": invoice.currency,
		"company": invoice.company,
		"ref_doctype": INVOICE,
		"ref_docname": invoice.name,
		"customer_ref": invoice.customer,
		"customer_address": address if address and frappe.db.exists("Address", address) else None,
		**describe_payer(),
	}


def describe_payer() -> dict:
	"""The account that pays, never the contact of the invoice: that one may be a colleague."""
	fields = ["email", "first_name", "last_name", "mobile_no", "phone"]
	user = frappe.db.get_value("User", frappe.session.user, fields, as_dict=True)
	return {
		"customer_email": validate_email_address(user.email or "", throw=False) or None,
		"customer_forenames": user.first_name,
		"customer_surname": user.last_name,
		"customer_phone": user.mobile_no or user.phone,
	}


# -- the money arrives -----------------------------------------------------------------------------------


def settle_invoice(request):
	"""A paid request of an invoice is booked, once. Its row is locked by whoever read the provider."""
	if request.get(FLAG):
		return
	queued = queued_for_commit()
	frappe.db.savepoint("commera_invoice")
	try:
		with system_user_session():
			book_receipt(request)
	# The webhook, the sweep or the buyer's page reads the payment again.
	except RETRIED_ERRORS as error:
		read_it_again(error, queued)
	except Exception as error:
		frappe.db.rollback(save_point="commera_invoice")
		forget_queued_since(queued)
		frappe.clear_messages()
		frappe.log_error(
			title="The payment of an invoice could not be booked",
			reference_doctype=request.doctype,
			reference_name=request.name,
		)
		tell_about_a_payment_not_booked(request, error)


@in_team_language()
def tell_about_a_payment_not_booked(request, error: Exception):
	reason = _(
		"The payment of the invoice {0} could not be booked: {1}. Enter it by hand with the reference {2}, or"
		" refund it."
	)
	report_unplaced_payment(
		request,
		reason.format(request.ref_docname, error, request.order_ref),
		title="Payment of an invoice not booked",
	)


def book_late_payment(doc, method=None, payment_request=None):
	"""`on_late_payment` of an invoice: its request had closed when the provider confirmed the money."""
	payment_request.take_late_payment()


def book_receipt(request):
	name = request.ref_docname
	saved = frappe.db.get_value(
		REQUEST_DOCTYPE, request.name, ["ref_doctype", "capture_payment_entry"], as_dict=True, for_update=True
	)
	if saved.ref_doctype != INVOICE or saved.capture_payment_entry:
		return  # this replays a payment that is booked

	invoice = lock_invoice(name)
	require_current_reads(invoice)
	received, due = flt(request.amount), get_amount_due(invoice)
	notes = []
	if is_payable(invoice):
		# Made in the desk while the page was open: it lowers nothing by itself, so the receipt takes the whole invoice.
		with latest_committed_reads():
			notes = read_open_credits([name], for_update=True)
		entry = create_payment_entry(invoice, request.gateway, received, request.order_ref)
		surplus = flt(received - due, 2)
	else:
		entry = create_advance_entry(invoice, request.gateway, received, request.order_ref)
		surplus = received
	request.db_set("capture_payment_entry", entry.name, update_modified=False)
	credited = flt(sum(-get_amount_due(note) for note in notes), 2)
	given_back = flt(min(received, due) - max(due - credited, 0), 2)
	if surplus > CENT or given_back > CENT:
		tell_about_an_advance(request, invoice, surplus, given_back, [note.name for note in notes])
	if surplus < received:
		follow_the_order(request, invoice)


def require_current_reads(invoice):
	"""ERPNext works out what is owed from this transaction's own snapshot. When another payment was committed after
	it was taken, the receipt would be booked against an old balance: the whole transaction starts again."""
	seen = frappe.db.get_value(INVOICE, invoice.name, ["docstatus", "outstanding_amount"], as_dict=True)
	if (cint(seen.docstatus), flt(seen.outstanding_amount)) != (
		cint(invoice.docstatus),
		flt(invoice.outstanding_amount),
	):
		raise frappe.QueryDeadlockError(f"{invoice.name} changed while its payment was read")


@in_team_language()
def tell_about_an_advance(request, invoice, surplus: float, given_back: float = 0, credit_notes=()):
	"""Money the customer did not owe: booked as an advance, or `given_back` by credit notes nobody has used yet."""
	reasons = []
	if surplus > CENT:
		if cint(invoice.docstatus) == 2:
			reason = _("{0} arrived by {1} for the invoice {2}, which is cancelled.")
		else:
			reason = _("{0} arrived by {1} for the invoice {2}, beyond what was still owed on it.")
		reasons += [
			reason.format(money(surplus, request.currency_code), _(request.gateway), invoice.name),
			_("It is booked as an advance of the customer: use it on another invoice or refund it."),
		]
	if given_back > CENT:
		reason = _(
			"{0} of what arrived by {1} for the invoice {2} was already given back by the credit note {3}. That credit"
			" note is still open: use it on another invoice or refund it."
		)
		amount = money(given_back, request.currency_code)
		reasons.append(reason.format(amount, _(request.gateway), invoice.name, ", ".join(credit_notes)))
	reason = " ".join(reasons)
	invoice.add_comment("Info", reason)
	try:
		tell_the_shop(request.name, reason, subject=_("Payment beyond an invoice: {0}").format(invoice.name))
	except Exception:
		frappe.log_error(title="Could not tell the shop about a payment beyond an invoice")


def follow_the_order(request, invoice):
	"""An invoice of one order of the shop: the request then points at that order, as a card order's does, and the
	merchant's Refund finds the money where it always is. The receipt stays booked whatever happens here."""
	orders = {row.sales_order for row in invoice.items}
	order = orders.pop() if len(orders) == 1 else None
	if not order or frappe.db.get_value("Sales Order", order, "order_type") != STORE_ORDER_TYPE:
		return
	from commera.orders.packages import format_amount, log_fulfilment_event

	queued = queued_for_commit()
	frappe.db.savepoint("commera_invoice_order")
	try:
		request.db_set({"ref_doctype": "Sales Order", "ref_docname": order}, update_modified=False)
		received = format_amount(flt(request.amount), request.currency_code)
		log_fulfilment_event(
			order,
			_("{0} received · {1}").format(received, _(request.gateway)),
			"lucide-banknote",
			tone="green",
		)
		if get_order_due(frappe.get_doc("Sales Order", order)) <= 0:
			fire_event("order_paid", "Sales Order", order)
	except RETRIED_ERRORS:
		raise
	except Exception:
		frappe.db.rollback(save_point="commera_invoice_order")
		forget_queued_since(queued)
		request.update({"ref_doctype": INVOICE, "ref_docname": invoice.name})
		frappe.log_error(title="A paid invoice could not follow its order", reference_name=invoice.name)


# -- what the buyer reads when they come back ------------------------------------------------------------


def get_payment(name: str, reference_id: str) -> dict:
	"""How the payment opened for this invoice ended, asked at the provider while it is open."""
	require_own_paper(INVOICE, name)
	request = find_request(name, reference_id)
	if not request:
		frappe.throw(_("Payment not found"), frappe.DoesNotExistError)
	if request.status == "Pending":
		sync_pending_request(request)
		request.reload()
	answer = ask_again(request) if request.status in CLOSED_STATUSES else None
	return {
		"status": get_outcome(request, name, answer),
		"amount": flt(request.amount),
		"currency": request.currency_code,
		"invoice": describe_invoice(name),
	}


def find_request(name: str, reference_id: str):
	"""The payment, when it is one of this invoice: another's answers as one that does not exist."""
	found = frappe.db.get_value(REQUEST_DOCTYPE, reference_id, "name") or frappe.db.get_value(
		REQUEST_DOCTYPE, {"order_ref": reference_id}, "name"
	)
	request = frappe.get_doc(REQUEST_DOCTYPE, found) if found else None
	if request and ((request.ref_doctype, request.ref_docname) == (INVOICE, name) or paid_for(request, name)):
		return request
	return None


def paid_for(request, name: str) -> bool:
	"""The receipt of this payment is booked on this invoice, in whole or in part."""
	return bool(request.capture_payment_entry) and bool(
		frappe.db.exists(
			"Payment Entry Reference",
			{
				"parent": request.capture_payment_entry,
				"reference_doctype": INVOICE,
				"reference_name": name,
			},
		)
	)


def get_outcome(request, name: str, answer: str | None) -> str:
	if request.status == "Refunded":
		return "refunded"
	if request.status in PAID_STATUSES:
		if request.capture_payment_entry:
			# Booked by another request since this one began: the lock shows it, the reads of the books do not yet.
			if not frappe.db.exists("Payment Entry", request.capture_payment_entry):
				return "pending"
			return "paid" if paid_for(request, name) else "advance"
		return "unbooked" if request.get(FLAG) else "pending"
	return "pending" if request.status == "Pending" or is_unconfirmed(request, answer) else "failed"
