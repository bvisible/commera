# //// Neoffice — added file (no upstream equivalent)
"""An order collected in store, on the ERP's own deliveries (neoffice_theme/logistics): left without a word it was « Own
delivery », in the pool the drivers take their rounds from, and stayed there once its buyer had left with the goods."""

import frappe

from commera.orders.neo_lifecycle import is_pickup

# How the goods go, said by a Shipping Rule, an order and its delivery notes: "Carrier", "Own delivery" or "Pickup".
MODE, PICKUP, SENT = "neo_delivery_mode", "Pickup", ("Carrier", "Own delivery")
STATUS = "neo_delivery_status"


def say_it_is_collected(order, method=None) -> None:
	"""Sales Order before_insert: its delivery notes inherit it."""
	if is_pickup(order):
		write_mode(order)


def write_mode(doc) -> None:
	if doc.meta.has_field(MODE):
		doc.set(MODE, PICKUP)


def note_handed_over(note, when, person: str) -> None:
	"""The note is submitted as its buyer leaves with the goods: nothing waits to be collected."""
	if not note.meta.has_field(STATUS):
		return
	from neoffice_theme.logistics import status  # it alone writes the status

	told = {"neo_delivered_at": when, "neo_delivered_to": person}
	fields = {name: value for name, value in told.items() if note.meta.has_field(name)}
	status.set_status(note, status.DELIVERED, **fields)
