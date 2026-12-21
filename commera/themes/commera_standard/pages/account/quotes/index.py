import frappe
from frappe import _
from frappe.utils import cint

from commera.b2b.quotes import list_buyer_quotes


def get_context(context):
	context.title = _("Quote requests")  # //// Neoffice — the account menu's name for this page
	status = frappe.form_dict.get("status") or "all"
	page = max(cint(frappe.form_dict.get("page")) or 1, 1)
	context.quotes_page = list_buyer_quotes(status=status, page=page, page_size=20)
