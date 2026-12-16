# //// Neoffice — added file (no upstream equivalent). What the buyer's screen must do next to pay, beside the
# //// address to go to: a theme may show TWINT's QR code in place instead of following the redirect.
import frappe

from commera.api.payments import get_open_gateway_payment_request
from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE

QR_ACTION = "display_qr_payload"


def get_payment_action(quotation_name: str) -> dict:
	request = get_open_gateway_payment_request(quotation_name)
	intent_name = request and frappe.db.get_value(REQUEST_DOCTYPE, request, "order_ref")
	intent = intent_name and frappe.db.get_value(
		"Payment Intent", intent_name, ["next_action_type", "next_action_payload"], as_dict=True
	)
	if not intent or intent.next_action_type != QR_ACTION:
		return {"action": "redirect", "qr_svg": None, "pairing_token": None}
	payload = frappe.parse_json(intent.next_action_payload or "{}")
	return {"action": "qr", "qr_svg": payload.get("qr_svg"), "pairing_token": payload.get("pairing_token")}
