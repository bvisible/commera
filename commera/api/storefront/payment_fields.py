# //// Neoffice — added file (no upstream equivalent): the fields a provider draws before there is a payment (Wallee).
from frappe.utils.data import cstr

from commera.api.storefront import rate_limited_guest_api
from commera.commera_swiss_payments import actions
from commera.platform.db import retry_on_deadlock


@rate_limited_guest_api("POST", limit=100, seconds=60 * 60)
@retry_on_deadlock
def open_fields(payment_method: str) -> dict | None:
	"""Of the visitor's own cart. An invoice of the account has its own (invoices.open_fields)."""
	return actions.open_cart_fields(cstr(payment_method))
