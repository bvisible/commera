"""How checkout refuses a cart that is paid, has changed, or cannot be charged."""

import frappe
from frappe import _

from commera.localization.formatter import email_money as fmt_money  # //// Neoffice — the shop's currency


class CheckoutPriceChangedError(frappe.ValidationError):
	pass


def refuse_changed_checkout():
	frappe.throw(
		_("Your checkout has changed. Please review it before placing your order."),
		title=_("Checkout Changed"),
		exc=CheckoutPriceChangedError,
	)


def refuse_changed_total(total: float, currency: str):
	frappe.throw(
		_("Your order total has changed to {0}. Please review it before placing your order.").format(
			fmt_money(total, currency=currency)
		),
		title=_("Order Total Changed"),
		exc=CheckoutPriceChangedError,
	)


def refuse_paid_cart():
	frappe.throw(
		_("This order has already been paid. Open it from your account rather than changing the cart."),
		title=_("Already Paid"),
	)


def refuse_payment(message: str, quotation: str | None = None, **context):
	details = {"quotation": quotation, "user": frappe.session.user, **context}
	frappe.log_error(
		title=f"Checkout refused: {message}"[:140],
		message="\n".join(f"{key}: {value}" for key, value in details.items()),
		reference_doctype="Quotation" if quotation else None,
		reference_name=quotation,
		defer_insert=True,
	)
	frappe.throw(message)


# //// Neoffice — a payment opened elsewhere than on the checkout (an invoice of the account) comes back where it was
# //// opened: the page it names, or None for a cart's.
def get_opening_page(reference_id: str) -> str | None:
	"""`reference_id` is the request, or the gateway's own reference."""
	doctype = "Gateway Payment Request"
	return (
		frappe.db.get_value(doctype, reference_id, "redirect_to")
		or frappe.db.get_value(doctype, {"order_ref": reference_id}, "redirect_to")
		or None
	)
