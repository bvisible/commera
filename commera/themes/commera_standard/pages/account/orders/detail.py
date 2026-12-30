import frappe
from frappe import _

from commera import order_documents, order_export  # //// Neoffice — what a customer does with their order
from commera.seo import apply_title_template, default_seo
from commera.shop_themes.neo_orders_view import sign_in_when_refused  # //// Neoffice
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
	with sign_in_when_refused():  # //// Neoffice — the code of a return sheet has no key
		view = build_order_detail_view(order_id, order_key)
	context.order_view = view
	context.pay_csrf_token = order_documents.get_pay_token(context)  # //// Neoffice — see there
	context.order_export_url = get_order_export_url(view)  # //// Neoffice — see above
	context.seo = {
		**default_seo(),
		"title": apply_title_template(_("Order {0}").format(view["short_id"])),
		"noindex": True,
	}
	return context
