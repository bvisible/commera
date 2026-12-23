# //// Neoffice — added file (no upstream equivalent): the PDF of an invoice or of a delivery note, from the account.
import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils.data import cstr

from commera import account_papers


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
def download_invoice(name: str) -> None:  # permission-check: ok require_own_paper
	account_papers.download_pdf(account_papers.INVOICE, cstr(name))


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
def download_delivery_note(name: str) -> None:  # permission-check: ok require_own_paper
	account_papers.download_pdf(account_papers.DELIVERY, cstr(name))
