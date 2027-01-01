import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera.api.admin.price_gap import (
	get_wholesale_price_gap,
)
from commera.b2b.card import get_card  # //// Neoffice
from commera.b2b.quotes import (
	decline_quote as decline_quote_doc,
)
from commera.b2b.quotes import (
	format_quote_detail,
	list_admin_quotes,
	revise_admin_quote,
	save_admin_quote_pricing,
	send_admin_quote,
)
from commera.b2b.settings import is_b2b_enabled, validate_wholesale_list
from commera.commera_b2b import customer_list  # //// Neoffice
from commera.commera_b2b.refused_accounts import note_answer  # //// Neoffice
from commera.emails.notifications import send_wholesale_approved_email
from commera.platform.db import retry_on_deadlock
from commera.platform.roles import has_app_permission


def check_access(customer: str, permission: str):
	if not has_app_permission() or not is_b2b_enabled():
		raise frappe.PermissionError
	frappe.has_permission("Customer", doc=customer, ptype=permission, throw=True)


def check_quote_access(quote: str | None = None, permission: str = "read"):
	if not has_app_permission():
		raise frappe.PermissionError
	frappe.has_permission("Quotation", doc=quote, ptype=permission, throw=True)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_customer_b2b(customer: str):
	check_access(customer, "read")
	doc = frappe.get_doc("Customer", customer)
	return {
		"customer": doc.name,
		"customer_name": doc.customer_name,
		"b2b_status": doc.commera_b2b_status or "",
		"company_name": doc.commera_b2b_company_name or "",
		"notes": doc.commera_b2b_notes or "",
		"price_list": customer_list.get_given_list(doc) or "",  # //// Neoffice — on ERPNext's field
		"default_price_list": frappe.get_cached_doc("Commera Settings").b2b_default_price_list or "",
		# As on the Markets screen, staff may choose active selling lists without reading their prices.
		"price_list_options": customer_list.get_lists_to_offer(doc),  # //// Neoffice — sold in a market
		**get_card(
			doc
		),  # //// Neoffice — what their group and the shop give them, their first order, their credit
	}


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def save_customer_b2b(customer: str, b2b_status: str | None = None, price_list: str | None = None):
	check_access(customer, "write")
	doc = frappe.get_doc("Customer", customer, for_update=True)
	was_approved = doc.commera_b2b_status == "Approved"
	if b2b_status is not None:
		if b2b_status not in ("Approved", "Rejected", doc.commera_b2b_status or ""):
			frappe.throw(_("Choose a valid wholesale status."))
		if b2b_status == "Rejected":
			customer_list.take_back(doc)  # //// Neoffice — back to the public price at the desk too
		# //// Neoffice — the day a request was refused, for the list of requests
		note_answer(doc, b2b_status)
		doc.commera_b2b_status = b2b_status
	if price_list is not None:
		doc.commera_b2b_price_list = cstr(price_list).strip() or None
		validate_wholesale_list(doc.commera_b2b_price_list)
	# //// Neoffice — upstream's field is read by the shop alone: the list goes to ERPNext's, which the desk reads too.
	customer_list.keep_on_the_record(doc, price_list)
	if doc.commera_b2b_status == "Approved":
		name = customer_list.get_list_to_approve(doc)  # //// Neoffice — their group's, their shop's too
		if not name or doc.disabled:
			frappe.throw(_("Select a price list and enable this customer before approving wholesale access."))
		validate_wholesale_list(name)
	doc.save()
	emailed_to = None
	# //// Neoffice — the answer to a request has a letter of its own, already sent (account_requests.py)
	if (
		doc.commera_b2b_status == "Approved"
		and not was_approved
		and not frappe.flags.commera_answered_by_letter
	):
		try:
			emailed_to = send_wholesale_approved_email(doc)
		except Exception:
			frappe.log_error(
				title="Could not send the wholesale_approved email",
				reference_doctype="Customer",
				reference_name=doc.name,
			)
	return {**get_customer_b2b(customer), "emailed_to": emailed_to}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_quotes(
	status: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = 20,
	sort_by: str = "default",
	sort_order: str = "desc",
	conditions: list | str | None = None,
):
	check_quote_access(permission="read")
	return list_admin_quotes(
		status=status,
		search=search,
		start=start,
		page_length=page_length,
		sort_by=sort_by,
		sort_order=sort_order,
		conditions=conditions,
	)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_quote(quote: str):
	check_quote_access(quote=quote, permission="read")
	doc = frappe.get_doc("Quotation", quote)
	if not cint(doc.get("commera_is_b2b_quote")):
		# //// Neoffice — any buyer's, not only wholesale
		frappe.throw(_("This quotation was not asked for in the shop."), frappe.DoesNotExistError)
	return format_quote_detail(doc, for_buyer=False)


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def save_quote_pricing(
	quote: str,
	items: list[dict] | str | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
	preview_only: int | bool = 0,
):
	check_quote_access(quote=quote, permission="read" if cint(preview_only) else "write")
	parsed_items = frappe.parse_json(items) if isinstance(items, str) else items
	return save_admin_quote_pricing(
		quote,
		items=parsed_items,
		shipping_charge=shipping_charge,
		valid_till=valid_till,
		merchant_note=merchant_note,
		preview_only=bool(cint(preview_only)),
	)


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def send_quote(
	quote: str,
	items: list[dict] | str | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
):
	check_quote_access(quote=quote, permission="submit")
	parsed_items = frappe.parse_json(items) if isinstance(items, str) else items
	return send_admin_quote(
		quote,
		items=parsed_items,
		shipping_charge=shipping_charge,
		valid_till=valid_till,
		merchant_note=merchant_note,
	)


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def revise_quote(quote: str):
	check_quote_access(quote=quote, permission="write")
	return revise_admin_quote(quote)


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def decline_quote(quote: str, reason: str | None = None):
	check_quote_access(quote=quote, permission="write")
	doc = frappe.get_doc("Quotation", quote)
	if not cint(doc.get("commera_is_b2b_quote")):
		# //// Neoffice — any buyer's, not only wholesale
		frappe.throw(_("This quotation was not asked for in the shop."), frappe.DoesNotExistError)
	if cint(doc.docstatus) == 1:
		# Declining a sent quote cancels it.
		check_quote_access(quote=quote, permission="cancel")
	return decline_quote_doc(doc, reason=reason, by_buyer=False)
