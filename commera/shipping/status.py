import frappe
from frappe import _

# Carriers skip steps but never go back, except a re-attempt after a failed delivery. RTO only ends
# in Lost. A Draft can jump ahead: a plugin may record a shipment it booked elsewhere.
IN_FLIGHT = ("In Transit", "Out For Delivery", "Undelivered", "RTO", "Delivered", "Lost")
TRANSITIONS = {
	"Draft": ("Ready To Ship", "Pickup Scheduled", *IN_FLIGHT, "On Hold", "Cancelled"),
	"Ready To Ship": ("Pickup Scheduled", *IN_FLIGHT, "On Hold", "Cancelled"),
	"Pickup Scheduled": (*IN_FLIGHT, "On Hold", "Cancelled"),
	"In Transit": ("Out For Delivery", "Undelivered", "RTO", "Delivered", "Lost", "On Hold"),
	"Out For Delivery": ("Undelivered", "RTO", "Delivered", "Lost", "On Hold"),
	"Undelivered": ("In Transit", "Out For Delivery", "RTO", "Delivered", "Lost", "On Hold"),
	"On Hold": ("Ready To Ship", "Pickup Scheduled", *IN_FLIGHT, "Cancelled"),
	"RTO": ("Lost",),
	"Delivered": (),
	"Cancelled": (),
	"Lost": (),
}
SHIPMENT_STATUSES = tuple(TRANSITIONS)
TERMINAL_STATUSES = tuple(status for status, targets in TRANSITIONS.items() if not targets)
# Booked with the carrier but not yet handed over, so the carrier can still cancel or collect it.
AWAITING_PICKUP_STATUSES = ("Ready To Ship", "Pickup Scheduled")


def validate_status(status: str):
	if status not in TRANSITIONS:
		frappe.throw(_("{0} is not a known shipment status").format(frappe.bold(status)))


def can_advance(current: str, new: str) -> bool:
	return new in TRANSITIONS.get(current or "Draft", ())


def is_waiting_label(shipment) -> bool:
	"""//// Neoffice — a Swiss Post label is made while its parcel is still packed (orders/labels.py): it says nothing of the
	order yet, and its number is not the buyer's until the parcel leaves. Read as the latest shipment of the order, it hid
	the parcels that had already left."""
	status = shipment.custom_shipment_status
	if status == "On Hold":
		status = shipment.custom_status_before_hold
	return bool(shipment.custom_label_details) and status not in (*IN_FLIGHT, "Pickup Scheduled")


def is_unanswered_stamp(shipment) -> bool:
	"""//// Neoffice — Swiss Post was asked for this stamp and nothing came back: it may be charged. Nobody orders another one,
	nor ships the parcel, before the merchant has looked at WebStamp."""
	details = frappe.parse_json(shipment.get("custom_label_details") or "{}")
	return bool(details.get("asked_at")) and not shipment.get("custom_order_ref")


def is_terminal(status: str) -> bool:
	return status in TERMINAL_STATUSES
