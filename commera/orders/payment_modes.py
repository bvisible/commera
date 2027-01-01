# //// Neoffice — added file (no upstream equivalent)
"""The mode of payment and the account a receipt is booked with."""

import frappe
from frappe import _
from frappe.utils import flt, getdate

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.frappe15 import get_default_bank_cash_account  # ERPNext 15 has no fetch_balance

CASH_METHODS = ("Cash", "Cash on delivery")
TRANSFER_METHOD = "Bank transfer"


def get_asked_mode(order, invoice: str) -> str | None:
	"""The mode whose account the customer was asked to pay on: the order's own request draws its QR bill, an order on account is
	paid by the bill of its invoice. The shop may have changed its bank since.

	Any other invoice says nothing: drawn as the money is written down, it carries the company's default terms, which the
	customer never read."""
	from commera.commera_b2b.offline import ACCOUNT

	# a provider's request asks for no transfer
	filters = {"reference_doctype": "Sales Order", "reference_name": order.name, "docstatus": 1}
	filters |= {"payment_gateway_account": ("is", "not set")}
	asked = frappe.get_all(
		"Payment Request", filters=filters, pluck="mode_of_payment", order_by="creation desc"
	)
	if not asked and order.get("custom_ecommerce_payment_mode") == ACCOUNT:
		filters = {"parenttype": "Sales Invoice", "parent": invoice}
		asked = frappe.get_all("Payment Schedule", filters=filters, pluck="mode_of_payment", order_by="idx")
	mode = next(filter(None, asked), None)
	return mode if mode and frappe.db.get_value("Mode of Payment", mode, "type") != "Cash" else None


def resolve_receipt(order, invoices: list, display_method: str, named: str | None):
	"""(mode, account, its currency) of one receipt, whatever the number of invoices it pays: the bill of the first one names it.
	`named`: by the merchant at the counter."""
	open_invoice = next((invoice for invoice in invoices if flt(invoice.outstanding_amount) > 0), None)
	if not open_invoice:
		return None, None, None  # the receipt is refused: nothing is left to pay
	asked = get_asked_mode(order, open_invoice.name)
	return resolve_mode_of_payment(display_method, open_invoice.company, named=named, asked=asked)


def list_payment_modes(display_method: str, method: str, cash_modes: tuple) -> list[str]:
	"""The modes of payment a method may be booked with, the best first.

	A transfer goes first to the mode the shop chose for its transfers. Each name of ERPNext is followed by the word its
	installer wrote in the site's language: a French site has « Virement » and « Espèces », no « Wire Transfer » and no « Cash »,
	and its payments were booked with no mode, or as paid on delivery."""
	from commera.commera_b2b import offline
	from commera.orders.invoicing import PAYMENT_MODE_FALLBACKS  # it imports this module

	settings = offline.get_method_settings(offline.TRANSFER) if method == TRANSFER_METHOD else None
	language = frappe.db.get_default("lang") or "en"
	chosen = settings and settings.get("enabled") and settings.get("mode_of_payment")
	modes = [chosen, display_method, method]
	for name in (*PAYMENT_MODE_FALLBACKS.get(method, ()), *cash_modes):
		modes += [name, _(name, lang=language)]
	return list(dict.fromkeys(filter(None, modes)))


def resolve_mode_of_payment(
	display_method: str,
	company: str,
	*,
	named: str | None = None,
	asked: str | None = None,
) -> tuple[str | None, str | None, str | None]:
	"""Find the best matching Mode of Payment with a configured account for the company. Upstream's, in a file of ours.

	`named`: by the merchant at the counter, taken as it is, never read as a method. `asked`: see get_asked_mode, a transfer
	alone answers it."""
	from commera.orders.invoicing import PAYMENT_MODE_FALLBACKS  # it imports this module

	# the delivery dialog names the method in the staff's language: read it back to its key.
	method = {_(key): key for key in PAYMENT_MODE_FALLBACKS}.get(display_method, display_method)
	# only cash methods fall back to the cash modes and the cash account.
	is_cash = method in (*CASH_METHODS, COD_PAYMENT_MODE) or display_method == _("Cash")
	cash_modes = ("Cash", COD_PAYMENT_MODE) if is_cash else ()
	# a transfer or an online method never falls back to cash.
	asked = asked if method == TRANSFER_METHOD else None
	for candidate in dict.fromkeys((named, asked, *list_payment_modes(display_method, method, cash_modes))):
		if not candidate or not frappe.db.exists("Mode of Payment", candidate):
			continue
		# ERPNext refuses an entry on a mode switched off: another one of the method books it. The account a
		# customer was asked to pay on keeps their money all the same, with no mode.
		enabled = frappe.db.get_value("Mode of Payment", candidate, "enabled")
		if not enabled and candidate != asked:
			continue
		account = frappe.db.get_value(
			"Mode of Payment Account", {"parent": candidate, "company": company}, "default_account"
		)
		# ... nor on an account closed since, be it the one the customer was asked to pay on
		if not account or frappe.db.get_value("Account", account, "disabled"):
			continue
		bank = get_default_bank_cash_account(company, "Cash", mode_of_payment=candidate, fetch_balance=False)
		if bank and bank.get("account"):
			# no mode when it is switched off, see above
			return candidate if enabled else None, bank.get("account"), bank.get("account_currency")

	bank = get_default_bank_cash_account(company, "Cash" if is_cash else "Bank", fetch_balance=False)
	if not bank or not bank.get("account"):
		frappe.throw(
			_("Set a bank account for {0} before recording a payment by {1}.").format(
				company, _(display_method)
			)
		)
	return None, bank.get("account"), bank.get("account_currency")


def create_advance_entry(sales_invoice, payment_mode: str, paid_amount: float, reference_no: str):
	"""Money taken for an invoice that owes nothing any more (invoice_payments.py): the whole receipt, on no document, an
	advance of the invoice's customer."""
	from commera.orders.invoicing import (  # it imports this module
		convert_invoice_amount,
		gateway_mode_of_payment,
	)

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
