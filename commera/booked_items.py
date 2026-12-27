# //// Neoffice — added file (no upstream equivalent). What another app books for a day, and the cart never takes.
"""A class, a room by the hour, a tent for a weekend: shown with their price, booked on a page that asks for the day.
Hook commera_booked_items: function(item_codes) -> {item_code: address of that page, "" where the site takes no booking}."""

import frappe

from commera.shop_contact import get_contact

# Where the price is asked for, or read after signing in, the page says that first.
SAYS_SOMETHING_ELSE = ("price_on_request", "prices_hidden")


def get_booked_items(item_codes) -> dict[str, str]:
	"""{item: address} of those an app books. The same app refuses them in a cart (commera_line_checks, line_choices.py)."""
	booked, item_codes = {}, list(item_codes)
	for path in frappe.get_hooks("commera_booked_items") if item_codes else []:
		booked.update(frappe.get_attr(path)(item_codes) or {})
	return booked


def describe_booking(product) -> dict | None:
	"""{"sizes": {size: address}, "contact"}: what the page of a product leads to in place of the cart, None for the others.
	`contact` where the site takes no booking: whom to ask."""
	if any(product.get(flag) for flag in SAYS_SOMETHING_ELSE):
		return None
	booked = get_booked_items(variant["id"] for variant in product.get("variants") or [])
	return {"sizes": booked, "contact": None if all(booked.values()) else get_contact()} if booked else None
