from urllib.parse import urlencode

import frappe
from frappe import _

from commera.account_menu import quick_order_is_offered  # //// Neoffice — the way to the quick order
from commera.discovery import seo
from commera.referral_links import apply_link_code  # //// Neoffice — a link that carries a discount code
from commera.sdk.format import url


def get_context(context):
	if frappe.form_dict.get("checkout") and frappe.session.user != "Guest":
		forwarded = {
			key: value for key, value in frappe.form_dict.items() if key not in ("checkout", "lang", "cmd")
		}
		query = f"?{urlencode(forwarded)}" if forwarded else ""
		frappe.redirect(url(f"/cart/checkout{query}"))
	apply_link_code()  # //// Neoffice — before the page reads the cart; a forwarded shopper gets it on the checkout
	context.quick_order_offered = quick_order_is_offered()  # //// Neoffice
	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Cart"))
	return context
