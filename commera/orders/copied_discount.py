# //// Neoffice — added file (no upstream equivalent)
"""The discount of a return made at the desk or by the theme's returns window. ERPNext copies the whole discount of the
sale on it, and refuses one above the goods that come back: the cheapest article of an order with a code or a gift card
could not be returned. Under them, it gave the whole back for one article. An amount somebody typed is left as it is."""

import frappe
from frappe.utils import flt

from commera.discounts import document_shares
from commera.discounts.allocations import get_allocations
from commera.discounts.neo_pricing import get_code_part
from commera.discounts.pricing import apply_recorded_discounts
from commera.orders.neo_returns import share_the_discount
from commera.sdk import STORE_ORDER_TYPE

CENT = 0.005


def share_the_copied_discount(doc, method=None):
	"""Before a Sales Invoice or a Delivery Note is inserted, then before it is validated (neoffice_hooks.py). An app that
	comes first in before_validate counts the totals: ERPNext refused the whole discount there, and its message stayed on
	the screen of a return that was saved."""
	if not doc.get("is_return") or not doc.get("return_against"):
		return
	if doc.get("is_pos"):  # the till has paid the money of its own total back already
		return
	has_code = flt(doc.get("custom_code_order_discount"))
	typed_percentage = flt(doc.additional_discount_percentage)
	if not (flt(doc.discount_amount) or typed_percentage or has_code):
		return
	if not any(flt(row.qty) for row in doc.items) or not is_of_the_shop(doc):
		return
	if is_of_several_orders(doc):
		return
	before = doc.get_doc_before_save()
	original = frappe.get_doc(doc.doctype, doc.return_against)
	if not typed_percentage and is_to_share(doc, original, before):
		share(doc, original)
	elif has_code and (not before or typed_percentage or has_other_lines(doc, before)):
		count_the_code_inside(doc)


def count_the_code_inside(doc):
	"""The code's part of these goods is in the amount of the return, and not beside it: a new return still carries the
	sale's, above zero, whatever was typed as its discount."""
	doc.run_method("calculate_taxes_and_totals")
	doc.custom_code_order_discount = -get_code_part(doc)


def share(doc, original):
	"""Every return of the shop is counted here: the desk's, the returns window's (desk_returns.py) and the note the shop
	writes itself (doc_events/neo_delivery_note.py)."""
	if is_of_several_orders(doc, by_the_shop=True):
		return apply_recorded_discounts(doc)
	share_by_the_goods(doc, original)
	hold_to_what_is_left(doc, original)
	doc.flags.commera_share = flt(doc.discount_amount)


def share_by_the_goods(doc, original):
	delivery = doc.doctype == "Sales Invoice" and get_delivery(doc)
	share_the_discount(doc, original, with_delivery=bool(delivery))
	# Now and not in validate alone: ERPNext compares the note with what the invoice asks before it counts it again.
	apply_recorded_discounts(doc)


def hold_to_what_is_left(doc, original):
	"""A share goes by the goods, and forgets an amount somebody typed on an earlier return: never more than the earlier
	ones left, and at least what the goods still at the buyer's are worth too little to take."""
	earlier = read_earlier_returns(doc, original)
	if not earlier or not flt(original.discount_amount):
		return
	left = max(get_what_is_left(original, earlier), 0)
	goods, sold, points = abs(get_goods(doc)), flt(original.total), flt(original.get("loyalty_amount"))
	least = 0
	# Above the goods, a card or the points paid the delivery too: share_the_discount counts that.
	if flt(original.discount_amount) + points <= sold:
		unpaid = 1 - points / sold  # of a franc of goods, what the points did not pay
		still_out = max(sold - sum(abs(flt(row.total)) for row in earlier) - goods, 0)
		least = min(left - still_out * unpaid, goods)
	wanted = min(max(abs(flt(doc.discount_amount)), least), left)
	if abs(abs(flt(doc.discount_amount)) - wanted) >= CENT:
		doc.discount_amount = -flt(wanted, doc.precision("discount_amount"))
		count_the_code_inside(doc)


def read_earlier_returns(doc, original) -> list:
	filters = {"return_against": original.name, "is_return": 1, "docstatus": 1}
	return frappe.get_all(doc.doctype, filters=filters, fields=["total", "discount_amount"])


def get_what_is_left(original, earlier: list) -> float:
	return flt(original.discount_amount) - sum(abs(flt(row.discount_amount)) for row in earlier)


def is_to_share(doc, original, before) -> bool:
	"""ERPNext's copy on a new return, or the share it was just given: another app may have changed its lines since. On a
	draft, the share it had, when its lines are others or another return was submitted since: else the amount the screen
	showed is the one that is submitted."""
	if not flt(original.discount_amount):
		return False
	if not before:
		return is_copied(doc, original) or doc.flags.get("commera_share") == flt(doc.discount_amount)
	if abs(flt(before.discount_amount) - flt(doc.discount_amount)) >= CENT:
		return False  # typed since
	if not has_other_lines(doc, before) and not has_another_since(before):
		return False
	return was_counted(before, original)


def was_counted(draft, original) -> bool:
	"""Nobody typed the amount of this draft: it is the share of its goods, or what they would be given now."""
	amount, sold = abs(flt(draft.discount_amount)), flt(original.total)
	if sold and abs(flt(original.discount_amount) * abs(get_goods(draft)) / sold - amount) < 2 * CENT:
		return True
	for count in (share_by_the_goods, share):
		copy = frappe.get_doc(draft.as_dict())
		count(copy, original)
		if abs(abs(flt(copy.discount_amount)) - amount) < CENT:
			return True
	return False


def has_another_since(before) -> bool:
	"""Submitted or cancelled after this draft was last saved."""
	since = {
		"return_against": before.return_against,
		"docstatus": [">", 0],
		"modified": [">", before.modified],
	}
	return bool(frappe.db.exists(before.doctype, since))


def has_other_lines(doc, before) -> bool:
	return any(abs(get(doc) - get(before)) >= CENT for get in (get_goods, get_delivery))


def get_goods(doc) -> float:
	"""Not `total`: ERPNext counts it with the discount, and refuses one above the lines as they are now."""
	return sum(flt(row.qty) * flt(row.rate) for row in doc.items)


def get_delivery(doc) -> float:
	return sum(abs(flt(tax.tax_amount)) for tax in doc.taxes if tax.charge_type == "Actual")


def is_of_several_orders(doc, by_the_shop: bool = False) -> bool:
	"""ERPNext gives each line back with the part of its own order: nothing is left to share."""
	return document_shares.is_on_lines(doc) or document_shares.leave_the_others_discount(doc, by_the_shop)


def is_copied(doc, original, within: float = CENT) -> bool:
	"""The whole discount of the sale, or what its earlier returns left."""
	copies = (flt(original.discount_amount), get_what_is_left(original, read_earlier_returns(doc, original)))
	return any(abs(abs(flt(doc.discount_amount)) - copy) < within for copy in copies)


def is_of_the_shop(doc) -> bool:
	orders = {row.get("against_sales_order") or row.get("sales_order") for row in doc.items} - {None, ""}
	of_a_shop = {"name": ["in", sorted(orders)], "order_type": STORE_ORDER_TYPE}
	return bool(get_allocations(doc) or (orders and frappe.db.exists("Sales Order", of_a_shop)))
