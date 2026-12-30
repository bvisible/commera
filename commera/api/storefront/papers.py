# //// Neoffice — added file (no upstream equivalent): the papers of the account, an invoice, a delivery
# note, and what goes with a parcel that comes back.
import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils.data import cstr

from commera import account_papers
from commera.api.storefront import rate_limited_guest_api
from commera.orders import return_papers


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
def download_invoice(name: str) -> None:  # permission-check: ok require_own_paper
	account_papers.download_pdf(account_papers.INVOICE, cstr(name))


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=60, seconds=60 * 60, user_based=True)
def download_delivery_note(name: str) -> None:  # permission-check: ok require_own_paper
	account_papers.download_pdf(account_papers.DELIVERY, cstr(name))


# The label or the slip of an accepted return: for its buyer, or whoever holds the link sent to them.
@rate_limited_guest_api("GET", limit=60, seconds=60 * 60)
def download_return_paper(name: str, key: str | None = None) -> None:
	return_papers.download(cstr(name), key and cstr(key))
