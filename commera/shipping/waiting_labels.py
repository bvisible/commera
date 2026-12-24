# //// Neoffice — added file (no upstream equivalent)
"""What the stamp of a parcel says of its shipment, before the parcel leaves."""

import frappe

from commera.shipping.status import IN_FLIGHT


def is_waiting_label(shipment) -> bool:
	"""A Swiss Post label is made while its parcel is still packed (orders/labels.py): it says nothing of the order yet,
	and its number is not the buyer's until the parcel leaves. Read as the latest shipment of the order, it hid the
	parcels that had already left."""
	status = shipment.custom_shipment_status
	if status == "On Hold":
		status = shipment.custom_status_before_hold
	return bool(shipment.custom_label_details) and status not in (*IN_FLIGHT, "Pickup Scheduled")


def is_unanswered_stamp(shipment) -> bool:
	"""Swiss Post was asked for this stamp and nothing came back: it may be charged. Nobody orders another one, nor ships
	the parcel, before the merchant has looked at WebStamp."""
	details = frappe.parse_json(shipment.get("custom_label_details") or "{}")
	return bool(details.get("asked_at")) and not shipment.get("custom_order_ref")
