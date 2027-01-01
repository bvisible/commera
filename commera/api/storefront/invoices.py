# //// Neoffice — added file (no upstream equivalent): an invoice paid from the account.
import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils.data import cint, cstr, flt

from commera import invoice_payments
from commera.platform.db import retry_on_deadlock


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=300, seconds=60 * 60, user_based=True)
def get(name: str) -> dict:  # permission-check: ok require_own_paper
	return invoice_payments.describe_invoice(cstr(name))


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
@retry_on_deadlock
def open_fields(name: str, payment_method: str) -> dict | None:  # permission-check: ok require_own_paper
	return invoice_payments.open_fields(cstr(name), cstr(payment_method))


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
@retry_on_deadlock
def start_payment(
	name: str, payment_method: str, expected_total: float, draws_payment_form: bool = False
) -> dict:  # permission-check: ok require_own_paper
	return invoice_payments.start_payment(
		cstr(name), cstr(payment_method), flt(expected_total), bool(cint(draws_payment_form))
	)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=300, seconds=60 * 60, user_based=True)
@retry_on_deadlock
def get_payment(name: str, reference_id: str) -> dict:  # permission-check: ok require_own_paper
	return invoice_payments.get_payment(cstr(name), cstr(reference_id))
