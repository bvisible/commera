# //// Neoffice — added file (no upstream equivalent)
"""What a colleague gives for free in an open cart, kept in its timeline: ERPNext writes the same 0 for a price that was lost
(checkout/lines_at_zero.py)."""

import frappe
from erpnext.accounts.doctype.pricing_rule.utils import get_applied_pricing_rules
from frappe.utils import flt

from commera.checkout.prices import MARKET_FIELD
from commera.localization.formatter import email_money


def is_open_cart(doc) -> bool:
	return bool(doc.get(MARKET_FIELD)) and doc.docstatus == 0 and doc.order_type == "Shopping Cart"


def get_note(cart) -> dict:
	return {"comment_type": "Info", "reference_doctype": cart.doctype, "reference_name": cart.name}


def mark_gifts(cart) -> None:
	"""The lines a colleague puts at 0.00, read as received. The shopper's own steps save with the rights of the shop, and a copy
	of a cart gives nothing: its lines are at 0.00 for the reason of the first, whatever it was."""
	saved = cart.get_doc_before_save()
	if not saved or not is_open_cart(cart) or cart.flags.ignore_permissions:
		return
	before = {row.name: flt(row.rate) for row in saved.items}
	for row in cart.items:
		was_sold = (
			before[row.name] > 0 if row.name in before else not get_applied_pricing_rules(row.pricing_rules)
		)
		row.flags.given = flt(row.rate) <= 0 and was_sold


def note_gifts(cart) -> None:
	if not (saved := cart.get_doc_before_save()) or not is_open_cart(cart):
		return
	at_zero = {row.name for row in saved.items if not flt(row.rate)}
	if priced := [row.name for row in cart.items if row.name in at_zero and flt(row.rate) > 0]:
		frappe.db.delete("Comment", {**get_note(cart), "subject": ["in", priced]})
	for row in cart.items:
		if not row.flags.given or flt(row.rate):
			continue
		row.flags.given = False
		shown = f"{row.item_name}: {email_money(0, currency=cart.currency)}"
		note = {"doctype": "Comment", **get_note(cart), "subject": row.name, "content": shown}
		frappe.get_doc(note).insert(ignore_permissions=True)
