# //// Neoffice — added file (no upstream equivalent). What the buyer's screen must do next to pay, beside the
# //// address to go to: a theme may show TWINT's QR code in place instead of following the redirect.
from contextlib import contextmanager

import frappe
from frappe.utils.data import flt

from commera.checkout.session import (
	get_open_gateway_payment_request,  # //// Neoffice — moved out of commera.api.payments
)
from commera.commera_payment_gateways.connectors import (
	PROFILE_DOCTYPE,
	get_available_payment_modes,
	resolve_payment_mode,
)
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
	"""The methods whose card is typed in the page (Stripe, Wallee), with what the checkout needs to draw the provider's fields."""
	return ask_connectors("get_checkout_fields")


def open_cart_fields(payment_method: str) -> dict | None:
	"""For a provider that draws its fields on a payment of its own (Wallee): the visitor's cart as it stands."""
	from commera.checkout.charges import get_charge_amount
	from commera.checkout.gateways import get_checkout_payment_methods, get_gateway_customer
	from commera.checkout.neo_payments import get_gateway_address
	from commera.sdk.checkout import get_checkout_quotation

	quotation = get_checkout_quotation()
	method = resolve_payment_mode(payment_method)
	if method not in get_checkout_payment_methods(quotation):
		return None
	return open_provider_fields(
		{
			"gateway": method,
			"amount": get_charge_amount(quotation),
			"currency_code": quotation.currency,
			"company": quotation.company,
			"ref_doctype": quotation.doctype,
			"ref_docname": quotation.name,
			"customer_ref": quotation.party_name,
			"customer_address": get_gateway_address(quotation),
			**get_gateway_customer(quotation),
		}
	)


def open_provider_fields(payment: dict) -> dict | None:
	"""None sends the buyer to the provider's own page, which takes the same payment."""
	open_fields = getattr(get_connector_settings(payment["gateway"]), "open_checkout_fields", None)
	if not open_fields or flt(payment["amount"]) <= 0:
		return None
	try:
		return open_fields(frappe.get_doc({"doctype": REQUEST_DOCTYPE, **payment}))
	except Exception:
		frappe.log_error(title="The payment fields could not be opened", defer_insert=True)
		return None


def ask_connectors(what: str) -> dict[str, dict]:
	connectors = {method: get_connector_settings(method) for method in get_available_payment_modes()}
	answers = {
		method: getattr(settings, what)()
		for method, settings in connectors.items()
		if hasattr(settings, what)
	}
	return {method: answer for method, answer in answers.items() if answer}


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
