import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.account_menu import get_shop_pages  # //// Neoffice
from commera.discovery.seo import apply_title_template, default_seo
from commera.orders.shopper_view.order_list import build_order_list_view
from commera.shop_themes.papers_view import get_overdue_notice  # //// Neoffice

no_cache = True


def get_context(context):
	page = max(cint(frappe.form_dict.get("page")), 1)
	status_filter = cstr(frappe.form_dict.get("status") or "all").strip().lower()
	context.orders_view = build_order_list_view(page=page, page_size=10, status_filter=status_filter)
	# //// Neoffice — the account opens on this page
	context.overdue_notice = get_overdue_notice() if "invoices" in get_shop_pages() else None
	context.seo = {**default_seo(), "title": apply_title_template(_("Orders")), "noindex": True}
	return context
