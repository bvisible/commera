# //// Neoffice — added file (no upstream equivalent)
"""The shop's promises and trust items, shown under the buy buttons of a product page."""

import frappe
from frappe.utils import flt  # //// Neoffice — see get_free_shipping_promise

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
	"""Delivery time, free delivery, return days, a note and the trust items, when the shop set any."""
	settings = frappe.get_cached_doc("Commera Settings")
	texts = translate([settings], TEXT_FIELDS, doctype="Commera Settings")[0]
	trust = {
		"delivery_delay": texts["custom_delivery_delay"].value,
		"free_shipping": get_free_shipping_promise(
			settings
		),  # //// Neoffice — the old shop's « free from X » line
		"return_days": settings.get("return_period") or settings.get("custom_return_days"),
		"note": texts["custom_promise_note"].value,
		"items": [
			{"label": row.label, "icon": ICONS.get(row.icon, "check")}
			for row in settings.get("custom_trust_items") or []
			if row.label
		],
	}
	return {key: value for key, value in trust.items() if value} or None


def get_free_shipping_promise(settings) -> str | None:
	"""The amount from which the shop delivers free, written in the shop's currency; None when it says none."""
	# //// Neoffice — added function: the old shop printed this line under the buy button (utils/promises.py).
	amount = flt(settings.get("custom_free_shipping_from"))
	if amount <= 0:
		return None
	from commera.sdk.format import money
	from commera.store_config import get_store_currency

	return money(amount, get_store_currency())


def keep_return_period(doc, method=None):
	"""Commera Settings validate: the two return fields say one thing, whichever was typed."""
	if doc.has_value_changed("return_period"):
		doc.custom_return_days = doc.return_period
	elif doc.has_value_changed("custom_return_days"):
		doc.return_period = doc.custom_return_days
