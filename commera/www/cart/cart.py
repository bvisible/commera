import frappe  # //// Neoffice — who opens the page, and with what
from frappe import _

from commera.localization.cart_currency import get_cart_delivery_configuration
from commera.referral_links import apply_link_code  # //// Neoffice — a link that carries a discount code

no_cache = True


def get_context(context):
	# //// Neoffice — before the cart is drawn, so the page shows the code already on it. With `checkout` the page leaves
	# for the checkout by itself (resume_checkout_after_sign_in): the code waits, and the checkout says why it is refused.
	if "checkout" not in frappe.form_dict or frappe.session.user == "Guest":
		apply_link_code()
	context.delivery_charge, context.delivery_charge_applicable_below = get_cart_delivery_configuration()
	context.breadcrumbs = [
		{
			"label": _("Cart"),
			"href": "#",
		}
	]
