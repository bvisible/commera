import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cstr, now_datetime  # //// Neoffice

from commera import shop  # //// Neoffice
from commera.b2b.neo_quotes import validate_order_number  # //// Neoffice
from commera.b2b.neo_settings import plain_line  # //// Neoffice
from commera.b2b.quote_access import may_act  # //// Neoffice
from commera.b2b.quote_requests import submit_request  # //// Neoffice — see request_quote
from commera.b2b.quotes import (
	decline_quote as decline_quote_doc,
)
from commera.b2b.quotes import (
	format_quote_detail,
	list_buyer_quotes,
	load_buyer_quote,
	start_buyer_quote_payment,
)

# //// Neoffice — plain_line: what a buyer types is kept without markup
from commera.b2b.settings import get_wholesale_customer, is_b2b_enabled
from commera.b2b.visitor_request import announce_customer_request  # //// Neoffice
from commera.checkout.approval import get_checkout_version, validate_checkout_version
from commera.checkout.refused_rights import keep_refused_right  # //// Neoffice
from commera.checkout.session import lock_for_edit, save_cart_quotation
from commera.customers.party import get_existing_party_ref, get_party
from commera.localization.market_prices import MarketPrices  # //// Neoffice
from commera.platform.db import retry_on_deadlock
from commera.sdk.cart import get_open_cart_quotation


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=10, seconds=3600, user_based=True)
@retry_on_deadlock
def apply_for_b2b(company_name: str, notes: str | None = None) -> dict:
	"""The applicant may request review of their own account, never edit its ERP identity or terms."""
	if frappe.session.user == "Guest" or not is_b2b_enabled():
		raise frappe.PermissionError
	company_name = plain_line(company_name)  # //// Neoffice
	notes = cstr(notes).strip()
	if not company_name or len(company_name) > 140 or len(notes) > 2000:
		frappe.throw(_("Enter a business name of up to 140 characters and notes of up to 2,000 characters."))
	existing = get_existing_party_ref(frappe.session.user)
	if existing and (existing[0] != "Customer" or existing[2]):
		raise frappe.PermissionError
	party = get_party()
	if party.doctype != "Customer" or party.disabled:
		raise frappe.PermissionError
	customer = frappe.get_doc("Customer", party.name, for_update=True)
	if not any(row.user == frappe.session.user for row in customer.portal_users):
		raise frappe.PermissionError
	if customer.commera_b2b_status not in ("Pending", "Approved"):
		customer.commera_b2b_company_name = company_name
		customer.commera_b2b_notes = notes
		customer.commera_b2b_status = "Pending"
		# //// Neoffice — the merchant's wholesale page says when and in which shop it was asked.
		customer.commera_b2b_requested_on = now_datetime()
		customer.commera_b2b_requested_shop = (shop.get_profile() or {}).get(
			"name"
		) or shop.get_default_name()
		# The shopper owns this portal link. Only the application fields above are writable here.
		customer.save(ignore_permissions=True)
		# //// Neoffice — upstream tells nobody: the request waited until the merchant opened the page.
		announce_customer_request(customer)
	return {"status": customer.commera_b2b_status, "company_name": customer.commera_b2b_company_name}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=60, seconds=3600, user_based=True)
@retry_on_deadlock
def set_checkout_po_number(po_no: str | None = None, expected_version: str | None = None) -> dict:
	customer = get_wholesale_customer()
	if not customer:
		raise frappe.PermissionError
	quotation = get_open_cart_quotation()
	if not quotation:
		frappe.throw(_("Enter your address first."), frappe.DoesNotExistError)
	value = plain_line(po_no)  # //// Neoffice
	if len(value) > 140:
		frappe.throw(_("Use at most 140 characters for your PO number."))
	lock_for_edit(quotation)
	if (
		quotation.docstatus
		or quotation.party_name != customer.name
		or not quotation.commera_is_wholesale
		# //// Neoffice — the list this buyer is charged now, which may be the shop's.
		or quotation.selling_price_list != MarketPrices.current().sale_price_list
	):
		raise frappe.PermissionError
	validate_checkout_version(quotation, expected_version)
	if value != (quotation.commera_b2b_po_no or ""):
		# //// Neoffice — upstream lets the cart be paid, then ERPNext refuses its order
		validate_order_number(quotation, value)
		quotation.commera_b2b_po_no = value or None
		save_cart_quotation(quotation)
	return {"po_no": value, "version": get_checkout_version(quotation)}


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=3600, user_based=True)
@retry_on_deadlock
def request_quote(
	po_no: str | None = None,
	needed_by: str | None = None,
	buyer_note: str | None = None,
	billing_address: str | None = None,
	shipping_address: str | None = None,
	lines: list[dict] | str | None = None,
) -> dict:
	# //// Neoffice — one way in for every request: the shop is told and the buyer gets their copy (quote_requests.py)
	if frappe.session.user == "Guest":
		raise frappe.PermissionError
	parsed_lines = frappe.parse_json(lines) if isinstance(lines, str) else lines
	created = submit_request(  # //// Neoffice — upstream: submit_quote_request
		lines=parsed_lines,
		po_no=po_no,
		needed_by=needed_by,
		note=buyer_note,  # //// Neoffice — upstream: buyer_note
		billing_address=billing_address,
		shipping_address=shipping_address,
		# //// Neoffice — upstream: clear_cart; submit_request reads it from `lines`
	)
	quotation, _customer = load_buyer_quote(created["name"])
	return format_quote_detail(quotation, for_buyer=True)
	# //// Neoffice — end


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_buyer_quotes(status: str | None = None, page: int = 1, page_size: int = 20) -> dict:
	return list_buyer_quotes(status=status, page=page, page_size=page_size)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_buyer_quote(quote_name: str) -> dict:
	quotation, _ = load_buyer_quote(quote_name)
	return format_quote_detail(quotation, for_buyer=True)


# //// Neoffice — allow_guest: the link of the quote's e-mail pays it (`key`), checked by load_buyer_quote
@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=3600, user_based=True)
@retry_on_deadlock
@keep_refused_right  # //// Neoffice — a sale refused for a right only the desk has was lost without a trace
def start_quote_payment(
	quote_name: str,
	payment_mode: str = "",
	po_no: str | None = None,
	expected_total: float | None = None,
	payment_phone: str | None = None,
	billing_address: str | None = None,
	shipping_address: str | None = None,
	birth_date: str | None = None,  # //// Neoffice — asked by a method with a minimum age
	accepted_method_terms: bool = False,  # //// Neoffice — the terms of the chosen method
	installment_plan: str | None = None,  # //// Neoffice — an invoice paid in parts
	key: str | None = None,  # //// Neoffice — the link of the quote's e-mail
) -> dict:  # //// Neoffice — permission-check: ok the quote's own customer, or the key of its email
	return start_buyer_quote_payment(
		quote_name,
		payment_mode,
		po_no=po_no,
		expected_total=expected_total,
		payment_phone=payment_phone,
		billing_address=billing_address,
		shipping_address=shipping_address,
		birth_date=birth_date,  # //// Neoffice
		accepted_method_terms=accepted_method_terms,  # //// Neoffice
		installment_plan=installment_plan,  # //// Neoffice
		key=key,  # //// Neoffice
	)


# //// Neoffice — allow_guest, `key`: declined by the link of its e-mail too
@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=30, seconds=3600, user_based=True)
@retry_on_deadlock
# //// Neoffice — permission-check: ok the quote's own customer, or the key of its email
def decline_quote(quote_name: str, reason: str | None = None, key: str | None = None) -> dict:
	quotation, _ = load_buyer_quote(quote_name, key=key)  # //// Neoffice — key
	# //// Neoffice — a withdrawn buyer still reads their quote (load_buyer_quote); acting on it stays closed.
	if not may_act(quotation):
		raise frappe.PermissionError
	return decline_quote_doc(quotation, reason=reason, by_buyer=True)
