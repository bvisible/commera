# //// Neoffice — added file (no upstream equivalent)
"""The shop's promises and trust items, shown under the buy buttons of a product page."""

import frappe

from commera.webshop_catalog.keys import is_on

ICON_OPTIONS = (
	"Check",
	"Store",
	"Truck",
	"Lock",
	"Credit Card",
	"Shield",
	"Clock",
	"Gift",
	"Heart",
	"Star",
	"Phone",
	"Award",
)
# The theme draws a few icons: the others of the webshop's list show a check.
ICONS = {
	"Check": "check",
	"Store": "store",
	"Truck": "truck",
	"Clock": "clock",
	"Heart": "heart",
	"Star": "star",
}


def get_trust() -> dict | None:
	"""Delivery time, return days, a note and the trust items, when the part is on and the shop set any."""
	if not is_on("trust_items"):
		return None
	settings = frappe.get_cached_doc("Commera Settings")
	trust = {
		"delivery_delay": settings.get("custom_delivery_delay"),
		"return_days": settings.get("custom_return_days"),
		"note": settings.get("custom_promise_note"),
		"items": [
			{"label": row.label, "icon": ICONS.get(row.icon, "check")}
			for row in settings.get("custom_trust_items") or []
			if row.label
		],
	}
	return {key: value for key, value in trust.items() if value} or None
