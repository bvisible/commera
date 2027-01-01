from contextlib import nullcontext  # //// Neoffice
from urllib.parse import urlencode

import frappe
from frappe import _

from commera import order_documents, order_export  # //// Neoffice — what a customer does with their order
from commera.discovery.seo import apply_title_template, default_seo
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.sdk.format import url
from commera.shop_themes.neo_orders_view import sign_in_when_refused  # //// Neoffice

no_cache = True


# //// Neoffice — the owner's spreadsheet of the order; None for anyone else.
def get_order_export_url(view):
	if not view.get("is_owner"):
		return None
	return order_export.get_download_url(view["order"]["name"])


def get_context(context):
	order_id = frappe.form_dict.get("order_id")
	order_key = frappe.form_dict.get("key") or None
	try:
		# //// Neoffice — the code of a return sheet has no key: who reads it signs in, and comes back to the request
		with nullcontext() if order_key else sign_in_when_refused():
			view = build_order_detail_view(order_id, order_key)
	except frappe.PermissionError:
		return get_unavailable_context(context, order_id)
	context.order_view = view
	context.pay_csrf_token = order_documents.get_pay_token(context)  # //// Neoffice — see there
	context.order_export_url = get_order_export_url(view)  # //// Neoffice — see above
	context.seo = {
		**default_seo(),
		"title": apply_title_template(_("Order {0}").format(view["short_id"])),
		"noindex": True,
	}
	return context


def get_unavailable_context(context, order_id):
	context.template_suffix = "unavailable"
	context.http_status_code = 403
	context.login_url = None
	if frappe.session.user == "Guest":
		return_to = f"{url('/account/orders/detail')}?{urlencode({'order_id': order_id or ''})}"
		context.login_url = f"{url('/account/login')}?{urlencode({'redirect-to': return_to})}"
	context.seo = {
		**default_seo(),
		"title": apply_title_template(_("This order link no longer works")),
		"noindex": True,
	}
	return context
