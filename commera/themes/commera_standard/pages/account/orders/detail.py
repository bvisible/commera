import frappe
from frappe import _

from commera import order_export  # //// Neoffice — the order as a spreadsheet (order_export.py)
from commera.seo import apply_title_template, default_seo
from commera.shop_themes.orders_view import build_order_detail_view

no_cache = True


# //// Neoffice — the owner's spreadsheet of the order; None for anyone else.
def get_order_export_url(view):
	if not view.get("is_owner"):
		return None
	return order_export.get_download_url(view["order"]["name"])


def get_context(context):
	order_id = frappe.form_dict.get("order_id")
	order_key = frappe.form_dict.get("key") or None
	view = build_order_detail_view(order_id, order_key)
	context.order_view = view
	# //// Neoffice — the « Pay » form posts with the session's token (order_documents.py)
	pay_url = (view.get("documents") or {}).get("pay_url")
	context.pay_csrf_token = frappe.sessions.get_csrf_token() if pay_url else None
	context.order_export_url = get_order_export_url(view)  # //// Neoffice — see above
	context.seo = {
		**default_seo(),
		"title": apply_title_template(_("Order {0}").format(view["short_id"])),
		"noindex": True,
	}
	return context
