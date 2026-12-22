from frappe import _

from commera.localization.cart_currency import get_cart_delivery_configuration
from commera.referral_links import apply_link_code  # //// Neoffice — a link that carries a discount code

no_cache = True


def get_context(context):
	apply_link_code()  # //// Neoffice — before the cart is drawn, so the page shows the code already on it
	context.delivery_charge, context.delivery_charge_applicable_below = get_cart_delivery_configuration()
	context.breadcrumbs = [
		{
			"label": _("Cart"),
			"href": "#",
		}
	]
