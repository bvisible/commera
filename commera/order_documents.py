# //// Neoffice — added file (no upstream equivalent): what the old order page let a customer do.
"""ERPNext's order page, which the shop's replaces (account_menu.py), let a customer print the order, pay it where
the site offers that and read its public attachments. The shop's page offers the same, under the same rules."""

from urllib.parse import urlencode

import frappe
from frappe.utils.jinja import get_jenv

from commera.shop_themes.storefront_header import render_storefront_header

PAY_METHOD = "/api/method/erpnext.accounts.doctype.payment_request.payment_request.make_payment_request"


def get_order_documents(sales_order, payable: bool) -> dict:
	"""{"print_url", "pay_url", "pay_fields", "pay_amount", "attachments"} of an order this session owns or orders
	for. `payable`: the shop still waits for this order's payment. ERPNext takes the payment by POST only."""
	try:
		from erpnext.templates.pages.order import get_attachments, get_payment_details
	except ImportError:  # ERPNext 17 removed its order page, and paying from it (erpnext 7dd82b8c).
		get_attachments, get_payment_details = get_public_files, offer_no_payment

	documents = {"print_url": None, "pay_url": None, "pay_fields": {}, "pay_amount": 0, "attachments": []}
	# The check `/printview` itself makes: no button that would answer « Not permitted ».
	if frappe.has_website_permission(sales_order) or sales_order.has_permission("print"):
		documents["print_url"] = "/printview?" + urlencode(
			{
				"doctype": sales_order.doctype,
				"name": sales_order.name,
				"format": frappe.get_meta(sales_order.doctype).default_print_format or "Standard",
			}
		)
		show_pay, amount = get_payment_details(sales_order)
		if show_pay and payable and sales_order.docstatus == 1:
			documents["pay_amount"] = amount
			documents["pay_url"] = PAY_METHOD
			documents["pay_fields"] = {
				"dn": sales_order.name,
				"dt": sales_order.doctype,
				"submit_doc": 1,
				"order_type": "Shopping Cart",
			}
		documents["attachments"] = get_attachments(sales_order.doctype, sales_order.name)
	return documents


def get_pay_token(context) -> str | None:
	"""The session's token for the « Pay » form, or None when there is nothing to pay. A session has none until a page asks for one:
	the head of the page and its templates, made before, say the same one from here, or each call of its scripts answers 400."""
	if not (context.order_view.get("documents") or {}).get("pay_url"):
		return None
	if not frappe.session.data.csrf_token:
		get_jenv().globals["frappe"]["session"]["csrf_token"] = frappe.sessions.get_csrf_token()
		if context.commera_header_content:
			context.commera_header_content = render_storefront_header(context.localization)
	return frappe.session.data.csrf_token


def get_public_files(doctype: str, name: str) -> list:
	"""The order's public files, as ERPNext's order page listed them."""
	return frappe.get_all(
		"File",
		fields=["name", "file_name", "file_url", "is_private"],
		filters={"attached_to_name": name, "attached_to_doctype": doctype, "is_private": 0},
	)


def offer_no_payment(doc) -> tuple[bool, float]:
	return False, 0
