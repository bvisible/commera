# //// Neoffice — added file (no upstream equivalent): the page of the shop's quick order (quick_order.py).
import frappe
from frappe import _

from commera import quick_order
from commera.discovery.seo import apply_title_template, default_seo
from commera.sdk.format import url

no_cache = True


def get_context(context):
	page = quick_order.get_page()
	if page is None:
		# Quotes, a catalogue only, prices shown to nobody: the shop has no quick order. Its products stay.
		frappe.redirect(url("/products"))
	context.quick = {**page, "labels": quick_order.get_labels()}
	context.seo = {**default_seo(), "title": apply_title_template(_("Quick order")), "noindex": True}
	return context
