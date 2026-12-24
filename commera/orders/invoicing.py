# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt
"""Order invoicing, payment entry creation, multi-currency rounding, and COD settlement."""

# //// Neoffice — get_default_bank_cash_account comes from commera.frappe15 below: ERPNext 15's journal entry has no fetch_balance.
import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.accounts.general_ledger import get_debit_credit_allowance
from frappe import _
from frappe.query_builder import Order
from frappe.translate import print_language
from frappe.utils import getdate
from frappe.utils.data import cstr, flt

from commera.commera_b2b.offline import PICKUP, transfer_hold_lifted  # //// Neoffice — see book_order_payment
from commera.compat import make_sales_invoice
from commera.core import COD_PAYMENT_MODE, latest_committed_reads, system_user_session
from commera.frappe15 import get_default_bank_cash_account  # //// Neoffice — ERPNext 15 has no fetch_balance
from commera.item_price_guard import skip_auto_item_price
from commera.paid_checkout import keep_accepted_addresses
from commera.plugin_events import STORE_ORDER_TYPE, fire_event
from commera.refunds import is_cancelled  # //// Neoffice — see book_order_payment


def gateway_mode_of_payment(gateway: str) -> str:
	mode_of_payment = frappe.db.get_value("Mode of Payment", (gateway or "").strip(), "name")
	if not mode_of_payment:
		frappe.throw(_("No Mode of Payment found matching gateway {0}").format(frappe.bold(gateway)))
	return mode_of_payment


def create_sales_invoice(
	sales_order, payment_mode: str, paid_amount: float, reference_no: str | None, *, gateway_request=None
):
	sales_invoice = make_sales_invoice(sales_order.name, ignore_permissions=True)
	keep_accepted_addresses(sales_invoice, sales_order)
	sales_invoice.flags.ignore_permissions = True
	sales_invoice.insert()
	sales_invoice.submit()
	capture = create_payment_entry(sales_invoice, payment_mode, paid_amount, reference_no)
	if gateway_request and capture:
		gateway_request.db_set("capture_payment_entry", capture.name, update_modified=False)
	return sales_invoice


# //// Neoffice — see create_payment_entry.
AFTER_ANY_DISCOUNT = "9999-12-31"


def create_payment_entry(sales_invoice, payment_mode: str, paid_amount: float, reference_no: str | None):
	"""`paid_amount` is what the gateway charged, in the invoice currency."""
	receipt = convert_invoice_amount(sales_invoice, paid_amount, sales_invoice.party_account_currency)
	if receipt <= 0:
		return None
	outstanding = flt(sales_invoice.outstanding_amount)
	difference = flt(abs(receipt - outstanding), sales_invoice.precision("outstanding_amount"))
	is_settled = difference <= get_rounding_tolerance(sales_invoice)

	mode_of_payment = gateway_mode_of_payment(payment_mode)
	bank = get_default_bank_cash_account(
		sales_invoice.company, "Cash", mode_of_payment=mode_of_payment, fetch_balance=False
	)
	payment_entry = get_payment_entry(
		"Sales Invoice",
		sales_invoice.name,
		party_amount=outstanding if is_settled else min(receipt, outstanding),
		bank_account=bank.get("account"),
		bank_amount=convert_invoice_amount(sales_invoice, paid_amount, bank.get("account_currency")),
		# //// Neoffice — the gateway charged the whole amount. Before the date of an early payment discount, ERPNext
		# //// takes it off the receipt and books a loss for money that did arrive.
		reference_date=AFTER_ANY_DISCOUNT,
	)
	payment_entry.reference_date = getdate()  # //// Neoffice — the day of the receipt, see above
	set_payment_receipt(payment_entry, sales_invoice, paid_amount, is_settled)
	payment_entry.mode_of_payment = mode_of_payment
	if reference_no:
		# Load-bearing: refund_on_payment_entry matches a refund Payment Entry back to its gateway session on this.
		payment_entry.reference_no = reference_no
		payment_entry.reference_date = getdate()

	payment_entry.flags.ignore_permissions = True
	payment_entry.insert()
	payment_entry.submit()
	return payment_entry


# //// Neoffice — added function: money taken for an invoice that owes nothing any more (invoice_payments.py).
def create_advance_entry(sales_invoice, payment_mode: str, paid_amount: float, reference_no: str):
	"""The whole receipt, on no document: an advance of the invoice's customer."""
	mode_of_payment = gateway_mode_of_payment(payment_mode)
	bank = get_default_bank_cash_account(
		sales_invoice.company, "Cash", mode_of_payment=mode_of_payment, fetch_balance=False
	)
	account, currency = bank.get("account"), bank.get("account_currency")
	party_currency = sales_invoice.party_account_currency
	payment_entry = frappe.new_doc("Payment Entry")
	payment_entry.update(
		{
			"payment_type": "Receive",
			"company": sales_invoice.company,
			"cost_center": sales_invoice.get("cost_center"),
			"posting_date": getdate(),
			"mode_of_payment": mode_of_payment,
			"party_type": "Customer",
			"party": sales_invoice.customer,
			"paid_from": sales_invoice.debit_to,
			"paid_from_account_currency": party_currency,
			"paid_to": account,
			"paid_to_account_currency": currency,
			"paid_amount": convert_invoice_amount(sales_invoice, paid_amount, party_currency),
			"received_amount": convert_invoice_amount(sales_invoice, paid_amount, currency),
			"reference_no": reference_no,
			"reference_date": getdate(),
		}
	)
	if currency != sales_invoice.company_currency:
		payment_entry.target_exchange_rate = sales_invoice.conversion_rate
	payment_entry.setup_party_account_field()
	payment_entry.set_missing_values()
	payment_entry.set_exchange_rate()
	payment_entry.set_amounts()
	payment_entry.flags.ignore_permissions = True
	payment_entry.insert()
	payment_entry.submit()
	return payment_entry


def get_rounding_tolerance(sales_invoice) -> float:
	"""Up to half a minor unit per converted item row, tax row, total and receipt,
	capped at the drift ERPNext allows a Sales Invoice's GL entries."""
	if sales_invoice.party_account_currency == sales_invoice.currency:
		return 0
	precision = sales_invoice.precision("outstanding_amount")
	row_drift = (len(sales_invoice.items) + len(sales_invoice.taxes) + 2) * 10**-precision / 2
	return min(row_drift, get_debit_credit_allowance(sales_invoice.doctype, precision))


def set_payment_receipt(payment_entry, sales_invoice, paid_amount, is_settled):
	"""Record the whole charge. An overpayment stays unallocated, as a customer advance."""
	if not is_settled:
		payment_entry.paid_amount = convert_invoice_amount(
			sales_invoice, paid_amount, payment_entry.paid_from_account_currency
		)
	receipt = convert_invoice_amount(sales_invoice, paid_amount, payment_entry.paid_to_account_currency)
	if receipt is not None:
		payment_entry.received_amount = receipt
	if payment_entry.paid_from_account_currency == payment_entry.paid_to_account_currency:
		# ERPNext sets received_amount from paid_amount for accounts in the same currency.
		payment_entry.paid_amount = receipt
		payment_entry.set_amounts_in_company_currency()
		difference = flt(
			payment_entry.base_total_allocated_amount - payment_entry.base_received_amount,
			payment_entry.precision("difference_amount"),
		)
		if is_settled and difference:
			add_rounding_deduction(payment_entry, difference)
	payment_entry.set_amounts()


def add_rounding_deduction(payment_entry, amount):
	company = frappe.get_cached_doc("Company", payment_entry.company)
	account = get_rounding_account(company)
	if not account:
		frappe.throw(
			_("Set an Exchange Gain / Loss Account or Round Off Account for {0}").format(company.name)
		)
	payment_entry.append(
		"deductions", {"account": account, "cost_center": company.cost_center, "amount": amount}
	)


def get_rounding_account(company) -> str | None:
	return company.exchange_gain_loss_account or company.round_off_account


def convert_invoice_amount(sales_invoice, amount: float, currency: str | None) -> float | None:
	"""An invoice-currency amount in `currency`, at the invoice's own rate. None for a third currency,
	which ERPNext then converts at its exchange rate."""
	if currency == sales_invoice.currency:
		return flt(amount)
	if currency == sales_invoice.company_currency:
		return flt(
			flt(amount) * flt(sales_invoice.conversion_rate), sales_invoice.precision("outstanding_amount")
		)
	return None


def invoice_cod_order(sales_order_name: str):
	sales_order = frappe.get_doc("Sales Order", sales_order_name)
	if (
		sales_order.order_type != STORE_ORDER_TYPE
		# //// Neoffice — an order handed over at the counter without being paid is billed the same way.
		or sales_order.custom_ecommerce_payment_mode not in (COD_PAYMENT_MODE, PICKUP)
		or sales_order.docstatus != 1
		or sales_order.status == "Closed"
	):
		return
	# Locked as committed: two recomputes of a delivered order must not both book the cash.
	with latest_committed_reads():
		frappe.db.get_value("Sales Order", sales_order.name, "name", for_update=True)
		invoiced = frappe.db.get_values(
			"Sales Invoice Item",
			{"sales_order": sales_order.name, "docstatus": ["<", 2]},
			"name",
			limit=1,
			for_update=True,
		)
		if invoiced:
			return
		with print_language(sales_order.language), system_user_session(), skip_auto_item_price():
			# //// Neoffice — delivery bills the order, it does not bring the money in: 0 and no "order_paid". The
			# //// courier's cash or remittance is recorded when it arrives (record_payment).
			create_sales_invoice(sales_order, COD_PAYMENT_MODE, 0, sales_order.name)


PAYMENT_MODE_FALLBACKS = {
	"Cash": ("Cash", COD_PAYMENT_MODE),
	"Cash on delivery": (COD_PAYMENT_MODE, "Cash"),
	# //// Neoffice — money that goes to the bank never falls back to the cash drawer.
	"UPI": ("UPI", "Bank Transfer"),
	"UPI on delivery": ("UPI", "Bank Transfer"),
	"Bank transfer": ("Bank Transfer", "Wire Transfer", "Bank Draft"),
	"Courier remittance": ("Bank Transfer", "Wire Transfer"),
}
CASH_METHODS = ("Cash", "Cash on delivery")  # //// Neoffice — see resolve_mode_of_payment


def book_order_payment(
	sales_order: str,
	amount: float,
	method: str,
	expected_due: float | None = None,
	# //// Neoffice — money taken at the counter: the mode of payment, the till's session, and the ones the window showed (orders/till.py).
	at_the_counter: dict | None = None,
) -> dict:
	from commera.orders import till  # //// Neoffice
	from commera.orders.packages import format_amount, log_fulfilment_event
	from commera.orders.payments import (
		PAYMENT_REMARK_PREFIX,  # //// Neoffice
		require_payment_permission,
	)
	from commera.orders.picking import lock_sales_order

	require_payment_permission(sales_order)

	order = lock_sales_order(sales_order)
	if is_cancelled(order):  # //// Neoffice — by a credit note too
		frappe.throw(_("Cannot record a payment on a cancelled order."))

	precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	paid_amount = flt(amount, precision)
	if paid_amount <= 0:
		frappe.throw(_("Payment amount must be greater than zero."))

	due = flt(get_order_due(order), precision)
	if expected_due is not None and flt(expected_due, precision) != due:
		frappe.throw(_("The balance changed. Refresh the order and check its payments."))
	if due <= 0:
		frappe.throw(_("This order is already paid in full."))
	if paid_amount > due:
		frappe.throw(_("Payment amount cannot exceed the due balance of {0}.").format(due))

	display_method = cstr(method).strip() or _("Cash")
	# //// Neoffice — asked before the entry is written in the shop's name: whether this person may put money in that till.
	mode_of_payment, counted = None, {}
	if at_the_counter is not None:
		display_method = till.get_method_label(at_the_counter["method"])
		mode_of_payment = till.get_mode(
			at_the_counter["method"], at_the_counter.get("mode_of_payment"), order.company
		)
		counted = {
			"remarks": f"{PAYMENT_REMARK_PREFIX}{display_method}\n{till.COUNTER_REMARK}",
			**till.count_in(
				order, mode_of_payment, at_the_counter.get("session"), at_the_counter.get("seen")
			),
		}
	elif cstr(method).strip().lower() in (till.CARD, till.TWINT):
		mode_of_payment = till.guess_mode(cstr(method).strip().lower(), order.company)
	# //// Neoffice — a transfer order waits On Hold, which ERPNext refuses to invoice (commera_b2b).
	with transfer_hold_lifted(order):
		invoice = ensure_sales_invoice(order, paid_amount)
		# //// Neoffice — the mode and the till's session, see above.
		pe = submit_order_payment_entry(
			order, invoice, paid_amount, display_method, mode_of_payment=mode_of_payment, counted=counted
		)

	log_fulfilment_event(
		order.name,
		_("{0} received · {1}").format(format_amount(paid_amount, order.currency), display_method),
		"lucide-banknote",
		tone="green",
	)
	if get_order_due(order) <= 0:
		fire_event("order_paid", "Sales Order", order.name)
	return {"payment_entry": pe.name}


def get_order_due(order) -> float:
	"""The balance under the order lock: payments read as committed, summed at currency precision."""
	from commera.orders.neo_payments import read_credited_off  # //// Neoffice
	from commera.orders.packages import payable_total
	from commera.orders.payments import (
		read_order_payments_detail,
	)

	payments = read_order_payments_detail(order.name, for_update=True)
	precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	paid = flt(sum(flt(row["amount"]) for row in payments), precision)
	# //// Neoffice — less what came back before it was paid: the invoices ask for no more, and refuse more.
	credited = read_credited_off([order.name]).get(order.name, 0.0)
	total = flt(payable_total(order) - credited, precision)
	return max(flt(total - paid, precision), 0.0)


def order_outstanding_invoices(order):
	"""Read under the order lock as committed, so a payment booked while this request waited counts."""
	with latest_committed_reads():
		names = frappe.db.get_values(
			"Sales Invoice Item",
			{"sales_order": order.name, "docstatus": 1},
			"parent",
			pluck=True,
			for_update=True,
		)
		if not names:
			return []
		invoice_names = frappe.db.get_values(
			"Sales Invoice",
			{"name": ["in", names], "docstatus": 1, "is_return": 0, "outstanding_amount": [">", 0]},
			"name",
			pluck=True,
			order_by="posting_date asc, creation asc",
			for_update=True,
		)
		return [frappe.get_doc("Sales Invoice", name, for_update=True) for name in invoice_names]


def invoice_order_amount(invoice, amount):
	return (
		flt(amount)
		if invoice.party_account_currency == invoice.currency
		else flt(amount) / flt(invoice.conversion_rate or 1)
	)


def ensure_sales_invoice(order, paid_amount=0):
	invoices = order_outstanding_invoices(order)
	if paid_amount > 0 and any(
		row.sales_order and row.sales_order != order.name for invoice in invoices for row in invoice.items
	):
		frappe.throw(_("This order shares an invoice with another order. Record its payment in ERPNext."))
	available = sum(invoice_order_amount(invoice, invoice.outstanding_amount) for invoice in invoices)
	if not invoices or (available < paid_amount and flt(order.per_billed) < 100):
		with system_user_session():
			if order.docstatus == 0:
				order.flags.ignore_permissions = True
				order.submit()
			invoice = make_sales_invoice(order.name, ignore_permissions=True)
			keep_accepted_addresses(invoice, order)
			invoice.flags.ignore_permissions = True
			invoice.insert()
			invoice.submit()
			invoices.append(invoice)
	return invoices


def resolve_mode_of_payment(display_method: str, company: str) -> tuple[str | None, str | None, str | None]:
	"""Find the best matching Mode of Payment with a configured account for the company."""
	# //// Neoffice — the delivery dialog names the method in the staff's language: read it back to its key.
	method = {_(key): key for key in PAYMENT_MODE_FALLBACKS}.get(display_method, display_method)
	# //// Neoffice — only cash methods fall back to the cash modes and the cash account.
	is_cash = method in (*CASH_METHODS, COD_PAYMENT_MODE) or display_method == _("Cash")
	cash_modes = ("Cash", COD_PAYMENT_MODE) if is_cash else ()
	candidates = list(
		# //// Neoffice — a transfer or an online method never falls back to cash.
		dict.fromkeys([display_method, method, *PAYMENT_MODE_FALLBACKS.get(method, ()), *cash_modes])
	)
	for candidate in candidates:
		if not candidate or not frappe.db.exists("Mode of Payment", candidate):
			continue
		if not frappe.db.get_value(
			"Mode of Payment Account", {"parent": candidate, "company": company}, "default_account"
		):
			continue
		bank = get_default_bank_cash_account(company, "Cash", mode_of_payment=candidate, fetch_balance=False)
		if bank and bank.get("account"):
			return candidate, bank.get("account"), bank.get("account_currency")

	# //// Neoffice
	bank = get_default_bank_cash_account(company, "Cash" if is_cash else "Bank", fetch_balance=False)
	if not bank or not bank.get("account"):
		frappe.throw(
			_("Set a bank account for {0} before recording a payment by {1}.").format(
				company, _(display_method)
			)
		)
	return None, bank.get("account"), bank.get("account_currency")


def submit_order_payment_entry(
	order,
	invoices,
	paid_amount: float,
	display_method: str,
	*,
	mode_of_payment: str | None = None,  # //// Neoffice — named by the merchant at the counter
	counted: dict | None = None,  # //// Neoffice — what makes a till count this payment (orders/till.py)
):
	"""Allocate the receipt across outstanding invoices without creating an advance."""
	from commera.orders.payments import PAYMENT_REMARK_PREFIX

	with system_user_session():
		remaining = paid_amount
		payment_entry = None
		for invoice in invoices:
			share = min(remaining, invoice_order_amount(invoice, invoice.outstanding_amount))
			if share <= 0:
				continue
			# //// Neoffice — the mode the merchant named, when they named one.
			mode, account, account_currency = resolve_mode_of_payment(
				mode_of_payment or display_method, invoice.company
			)
			part = get_payment_entry(
				"Sales Invoice",
				invoice.name,
				party_amount=convert_invoice_amount(invoice, share, invoice.party_account_currency),
				bank_account=account,
				bank_amount=convert_invoice_amount(invoice, share, account_currency),
			)
			if payment_entry is None:
				payment_entry = part
			else:
				payment_entry.paid_amount += part.paid_amount
				payment_entry.received_amount += part.received_amount
				for reference in part.references:
					payment_entry.append("references", reference.as_dict())
			remaining = flt(remaining - share, 6)
		if remaining > 0.000001 or payment_entry is None:
			frappe.throw(_("Outstanding invoices cannot cover this payment."))
		payment_entry.mode_of_payment = mode
		payment_entry.reference_no = order.name
		payment_entry.reference_date = getdate()
		payment_entry.custom_remarks = 1
		payment_entry.remarks = f"{PAYMENT_REMARK_PREFIX}{display_method}"
		payment_entry.update(counted or {})  # //// Neoffice
		payment_entry.flags.ignore_permissions = True
		payment_entry.insert()
		payment_entry.submit()
		return payment_entry


def build_order_invoices_query():
	"""Submitted Sales Invoices joined to the Sales Order they were raised against, nothing selected yet.
	A payment's reference points at the invoice, never the order - so this walks Sales Invoice Item.sales_order."""
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	return (
		frappe.qb.from_(sales_invoice_item)
		.join(sales_invoice)
		.on(sales_invoice_item.parent == sales_invoice.name)
		.where(sales_invoice.docstatus == 1)
	)


def read_order_invoices(order_name: str | int) -> list:
	"""Submitted Sales Invoices for one order, newest first; credit notes excluded - the return mapper copies
	`sales_order` onto them too. `creation` is selected: Postgres rejects a DISTINCT ordered by a column it lacks."""
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	rows = (
		build_order_invoices_query()
		.select(sales_invoice.name, sales_invoice.creation)
		.distinct()
		.where(sales_invoice_item.sales_order == order_name)
		.where(sales_invoice.is_return == 0)
		.orderby(sales_invoice.creation, order=Order.desc)
	).run(as_dict=True)
	return [cstr(row.name) for row in rows]
