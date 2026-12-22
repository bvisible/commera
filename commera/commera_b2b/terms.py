# //// Neoffice — added file (no upstream equivalent). The terms of sale the buyer accepts before paying.
"""Where the shop names terms of sale, no payment starts before the buyer accepted them; the order keeps them."""

import frappe
from erpnext.setup.doctype.terms_and_conditions.terms_and_conditions import get_terms_and_conditions
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, now_datetime
from frappe.website.page_renderers.template_page import TemplatePage

from commera.core import system_user_session

SETTING = "custom_checkout_terms"
ACCEPTED_FIELD = "custom_terms_accepted_on"
# The shop's own page of the terms the checkout makes a buyer accept (www/terms-and-conditions).
PAGE = "/terms-and-conditions"


def get_checkout_terms() -> str | None:
	return frappe.db.get_single_value("Commera Settings", SETTING)


def get_site_sales_terms() -> dict:
	"""Builder's `site_sales_terms` hook: the record the checkout makes a buyer accept, and its page. Without
	terms it answers nothing, so the old shop's answer stays (the last app that answers wins there)."""
	name = get_checkout_terms()
	return {"name": name, "address": PAGE} if name else {}


class SalesTermsPage:
	"""The shop's terms of sale, ahead of the old shop's route rule that sends the same address to its own page."""

	def __init__(self, path, http_status_code=None):
		self.path = path
		self.http_status_code = http_status_code

	def can_render(self):
		from commera.localization import get_request_path

		asked = (get_request_path() or self.path).strip("/")
		return asked == PAGE.strip("/") and bool(get_checkout_terms())

	def render(self):
		return TemplatePage(PAGE.strip("/"), self.http_status_code or 200).render()


def require_accepted_terms(quotation):
	terms = get_checkout_terms()
	if terms and not (quotation.get("tc_name") == terms and quotation.get(ACCEPTED_FIELD)):
		# //// Neoffice — refuse_payment moved from commera.api.payments to the checkout state module (upstream's decomposition).
		from commera.checkout_state import refuse_payment

		refuse_payment(_("Please accept the terms and conditions to place your order."), quotation.name)


def record_acceptance(quotation, accepted: bool = True):
	terms = get_checkout_terms()
	if not terms:
		return
	values = {ACCEPTED_FIELD: None}
	if accepted:
		# The buyer may not read the document itself; ERPNext renders it in its own sandbox.
		with system_user_session():
			text = get_terms_and_conditions(terms, quotation.as_dict())
		values = {"tc_name": terms, "terms": text, ACCEPTED_FIELD: now_datetime()}
	frappe.db.set_value("Quotation", quotation.name, values, update_modified=False)
	quotation.update(values)


# Guest checkout: only the caller's own cart, rate limited.
@frappe.whitelist(allow_guest=True, methods=["POST"])  # nosemgrep: guest-whitelisted-method
@rate_limit(limit=200, seconds=60 * 60)
def accept_terms(accepted: int = 1):  # permission-check: ok guest checkout, the caller's own cart only
	from commera.checkout_state import (
		cart_write_lock,  # //// Neoffice — moved out of commera.api.payments by upstream
	)
	from commera.sdk.checkout import get_open_checkout

	quotation = get_open_checkout()
	with cart_write_lock(quotation):
		record_acceptance(quotation, bool(cint(accepted)))
	return {"accepted": bool(cint(accepted))}
