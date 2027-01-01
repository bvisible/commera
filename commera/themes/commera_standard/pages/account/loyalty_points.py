# //// Neoffice — added file (no upstream equivalent). The shopper's loyalty points (commera_loyalty).
import frappe
from frappe import _

from commera.discovery.seo import apply_title_template, default_seo

no_cache = True


def get_context(context):
	context.seo = {**default_seo(), "title": apply_title_template(_("Loyalty points")), "noindex": True}
	company = frappe.db.get_single_value("Commera Settings", "company")
	context.currency = company and frappe.get_cached_value("Company", company, "default_currency")
	return context
