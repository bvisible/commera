# //// Neoffice — added file (no upstream equivalent). What the buyer's screen must do next to pay, beside the
# //// address to go to: a theme may show TWINT's QR code in place instead of following the redirect.
from contextlib import contextmanager

import frappe

from commera.checkout_state import (
	get_open_gateway_payment_request,  # //// Neoffice — moved out of commera.api.payments
)
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE, get_available_payment_modes
from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE, has_payments

QR_ACTION = "display_qr_payload"


@contextmanager
def page_draws_forms(draws: bool):
	"""While a payment is started: the page asking can draw a gateway's form itself.

	Any other caller (another theme, an agent) keeps the gateway's own page, so this is never assumed.
	"""
	frappe.flags.commera_draws_payment_form = draws
	try:
		yield
	finally:
		frappe.flags.commera_draws_payment_form = False


@contextmanager
def payment_label(label: str):
	"""While a payment is started: what the provider writes beside the amount, in place of « Order at … »."""
	frappe.flags.commera_payment_label = label
	try:
		yield
	finally:
		frappe.flags.commera_payment_label = None


def get_embedded_form(gateway: str, order_ref: str) -> dict | None:
	"""What the checkout draws for a gateway that is paid inside it (Stripe, Payrexx, Wallee, TWINT, PayPal)."""
	draw = getattr(get_connector_settings(gateway), "get_embedded_form", None)
	return draw(order_ref) if draw else None


def get_provider_buttons() -> dict[str, dict]:
	"""The methods paid by the provider's own button (PayPal), with what the checkout needs to draw it."""
	return ask_connectors("get_checkout_button")


def get_provider_fields() -> dict[str, dict]:
	"""The methods whose card is typed in the page (Stripe), with what the checkout needs to draw the provider's fields."""
	return ask_connectors("get_checkout_fields")


def ask_connectors(what: str) -> dict[str, dict]:
	connectors = {method: get_connector_settings(method) for method in get_available_payment_modes()}
	return {
		method: getattr(settings, what)()
		for method, settings in connectors.items()
		if hasattr(settings, what)
	}


def get_connector_settings(gateway: str):
	settings = frappe.get_cached_value(PROFILE_DOCTYPE, gateway, "gateway_settings")
	return frappe.get_cached_doc(settings) if settings else None


def get_payment_action(quotation_name: str, draws_form: bool = False) -> dict:
	name = get_open_gateway_payment_request(quotation_name)
	request = name and frappe.db.get_value(REQUEST_DOCTYPE, name, ["gateway", "order_ref"], as_dict=True)
	return describe_action(request, draws_form)


def describe_action(request, draws_form: bool = False) -> dict:
	"""`request` is a Gateway Payment Request, or its gateway and order_ref."""
	if (
		draws_form
		and request
		and request.order_ref
		and (form := get_embedded_form(request.gateway, request.order_ref))
	):
		return {"action": "embed", "embed": form, "qr_svg": None, "pairing_token": None}
	# Only the payments app has Payment Intents: without it (Frappe 16) the order_ref is the gateway's own.
	intent_name = request and request.order_ref if has_payments() else None
	intent = intent_name and frappe.db.get_value(
		"Payment Intent", intent_name, ["next_action_type", "next_action_payload"], as_dict=True
	)
	if not intent or intent.next_action_type != QR_ACTION:
		return {"action": "redirect", "qr_svg": None, "pairing_token": None}
	payload = frappe.parse_json(intent.next_action_payload or "{}")
	return {"action": "qr", "qr_svg": payload.get("qr_svg"), "pairing_token": payload.get("pairing_token")}
