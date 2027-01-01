# //// Neoffice — added file (no upstream equivalent)
"""The webshop stays installed beside this shop. Once this one is open the calls by which the other orders answer nobody
(neo_storefront_access.guard_api_request): its cart is read by no page any more. A purchase begun there before, its payment
opened at a provider or its order placed, goes to its end there. Dies with the webshop."""

import frappe
from frappe.utils import cstr

from commera import closure
from commera.orders.access import PLACEHOLDER_PREFIX
from commera.webshop_catalog import takeover

FILLS_ITS_CART = "webshop.webshop.shopping_cart.cart.update_cart"
# They open the payment of a cart, or find again the one it has; the last then places the order that is paid on invoice.
FOLLOW_A_PAYMENT = frozenset(
	{
		"webshop.controllers.payment_handler.create_payment_request",
		"webshop.templates.pages.checkout.start_cart_intent",
		"webshop.templates.payments.paypal.create_paypal_payment_request",
		"webshop.webshop.doctype.webshopsi_settings.webshopsi_settings.on_payment_authorized",
	}
)
# Where each keeps the order it placed, a day long, under the token of the page that asked: asked again, it says that order.
KEEP_THE_ORDER = {
	"webshop.controllers.payment_handler.handle_direct_order": "direct_order_",
	"webshop.webshop.shopping_cart.offline_payment.place_offline_order": "webshop_offline_order_",
}
# What moved no money and will not.
DEAD = ("Cancelled", "Failed")


def is_over(method: str) -> bool:
	if method != FILLS_ITS_CART and method not in closure.OLD_SHOP_METHODS:
		return False
	return not takeover.is_serving() and not goes_on(method)


def goes_on(method: str) -> bool:
	"""Whether the call ends a purchase begun before this shop opened. The webshop goes on checking whose it is."""
	if method in KEEP_THE_ORDER:
		token = frappe.form_dict.get("idempotency_token")
		return bool(token and frappe.cache.get_value(f"{KEEP_THE_ORDER[method]}{token}"))
	return method in FOLLOW_A_PAYMENT and has_an_open_payment(get_cart())


def get_cart() -> str | None:
	"""The cart this call pays for, not ordered yet: the one it names if it is the buyer's own, else his last. An account's
	carts carry its address, a visitor's the cookie that shop gave."""
	filters = {"order_type": "Shopping Cart", "docstatus": 0}
	if named := frappe.form_dict.get("quotation_id"):
		filters["name"] = cstr(named)
	if frappe.session.user != "Guest":
		filters["contact_email"] = frappe.session.user
	elif (cookie := get_cookie()) and frappe.get_meta("Quotation").has_field("guest_session_id"):
		filters["guest_session_id"] = cookie
	else:
		return None
	return frappe.db.get_value("Quotation", filters, order_by="modified desc")


def get_cookie() -> str | None:
	request = getattr(frappe.local, "request", None)
	return request.cookies.get("guest_session_id") if request else None


def has_an_open_payment(cart: str | None) -> bool:
	"""That shop raises a payment on the cart, or on the draft order that stands for it until the money is there."""
	opening = takeover.get_opening()
	if not cart or not opening:
		return False
	alive = {"creation": ("<", opening), "status": ("not in", DEAD), "docstatus": ("<", 2)}
	return any(
		frappe.db.exists("Payment Request", {"reference_doctype": doctype, "reference_name": name, **alive})
		for doctype, name in (("Quotation", cart), ("Sales Order", f"{PLACEHOLDER_PREFIX}{cart}"))
	)
