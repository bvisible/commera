# //// Neoffice — added file (no upstream equivalent): any buyer asks for a quote.
import frappe
from frappe import _

from commera import guest_gates
from commera.b2b import quote_request_page, quote_requests
from commera.discovery import seo
from commera.sdk.format import url

no_cache = True


def get_context(context):
	page = quote_request_page.describe(frappe.form_dict)
	if page is None:
		# Requests are off, or the product has left the shop: the cart where there is one, else the products.
		has_cart = not frappe.form_dict.get("item") and not guest_gates.is_cart_closed()
		frappe.redirect(url("/cart" if has_cart else "/products"))
	context.request_page = page
	context.quote_offer = quote_requests.get_quote_offer()
	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Ask for a quote"))
	return context
