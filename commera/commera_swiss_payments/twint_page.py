# //// Neoffice — added file (no upstream equivalent). The data of the page that shows a TWINT payment's QR code.
import frappe
from frappe.utils import get_url
from frappe.utils.data import flt

from commera.checkout.payments import (
	validate_reference_owner,  # //// Neoffice — moved out of commera.api.payments
)
from commera.checkout.refusals import get_opening_page
from commera.commera_swiss_payments.gateway import (
	CHECKOUT_PATH,
	REQUEST_DOCTYPE,
	confirmation_url,
	has_payments,
)

CHANNEL = "twint_web"


def get_page_data(reference_id: str) -> dict:
	"""The QR code of a TWINT request, for the buyer who opened it: the same ownership check as the confirmation."""
	request = (
		has_payments()
		and reference_id
		and frappe.db.get_value(
			REQUEST_DOCTYPE,
			reference_id,
			["name", "ref_doctype", "ref_docname", "order_ref", "amount", "currency_code"],
			as_dict=True,
		)
	)
	intent = request and frappe.db.get_value(
		"Payment Intent",
		request.order_ref,
		["name", "channel", "status", "next_action_payload"],
		as_dict=True,
	)
	if not intent or intent.channel != CHANNEL:
		raise frappe.DoesNotExistError
	validate_reference_owner(request.ref_doctype, request.ref_docname)

	from payments.api.intent_access import web_access_token

	payload = frappe.parse_json(intent.next_action_payload or "{}")
	return {
		"reference_id": request.name,
		"intent_name": intent.name,
		"access_token": web_access_token(intent.name),
		"status": intent.status,
		"amount": flt(request.amount),
		"currency": request.currency_code,
		"qr_svg": payload.get("qr_svg"),
		"pairing_token": payload.get("pairing_token"),
		"confirmation_url": confirmation_url(request.name),
		"checkout_url": get_url(get_opening_page(request.name) or CHECKOUT_PATH),
	}
