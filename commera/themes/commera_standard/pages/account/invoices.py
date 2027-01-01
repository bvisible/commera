# //// Neoffice — added file (no upstream equivalent): the invoices of the account.
import frappe
from frappe import _
from frappe.utils.data import cint

from commera.discovery.seo import apply_title_template, default_seo
from commera.shop_themes.papers_view import build_invoice_list_view

no_cache = True


def get_context(context):
	context.view = build_invoice_list_view(page=max(cint(frappe.form_dict.get("page")), 1))
	context.seo = {**default_seo(), "title": apply_title_template(_("Invoices")), "noindex": True}
	return context
