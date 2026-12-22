# //// Neoffice — added file (no upstream equivalent)
"""The shop's promises and trust items, shown under the buy buttons of a product page."""

import frappe

from commera.localization.content import translate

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


# The shop's own sentences: a visitor reads them in their language.
TEXT_FIELDS = ["custom_delivery_delay", "custom_promise_note"]


def get_trust() -> dict | None:
	"""Delivery time, return days, a note and the trust items, when the shop set any. From which sum a delivery is free
	is read from the delivery rules, and nowhere else (shipping/free_delivery.py)."""
	settings = frappe.get_cached_doc("Commera Settings")
	texts = translate([settings], TEXT_FIELDS, doctype="Commera Settings")[0]
	trust = {
		"delivery_delay": texts["custom_delivery_delay"].value,
		"return_days": settings.get("return_period") or settings.get("custom_return_days"),
		"note": texts["custom_promise_note"].value,
		"items": [
			{"label": row.label, "icon": ICONS.get(row.icon, "check")}
			for row in settings.get("custom_trust_items") or []
			if row.label
		],
	}
	return {key: value for key, value in trust.items() if value} or None


def keep_return_period(doc, method=None):
	"""Commera Settings validate: the two return fields say one thing, whichever was typed."""
	if doc.has_value_changed("return_period"):
		doc.custom_return_days = doc.return_period
	elif doc.has_value_changed("custom_return_days"):
		doc.return_period = doc.custom_return_days
