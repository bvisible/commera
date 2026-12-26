import json

import frappe
from frappe.utils.data import flt

from commera.commera_loyalty.cart import get_gift_card_rows  # //// Neoffice
from commera.commera_loyalty.points import get_points_discount_rows  # //// Neoffice

ALLOCATIONS_FIELD = "custom_discount_allocations"


def get_allocations(doc) -> list[dict]:
	return frappe.parse_json(doc.get(ALLOCATIONS_FIELD) or "[]")


def set_allocations(doc, allocations: list[dict]):
	doc.set(ALLOCATIONS_FIELD, json.dumps(allocations) if allocations else None)


def get_allocation(selection, discount_class: str, amount: float, line: int | None = None) -> dict:
	return {
		"discount": selection.discount.name,
		"code": selection.code,
		"title": selection.discount.title,
		"discount_class": discount_class,
		"amount": flt(amount, 2),
		"line": line,
	}


def get_discount_rows(allocations: list[dict], classes: tuple = (), line: int | None = None) -> list[dict]:
	amounts = {}
	for allocation in allocations:
		if line is not None and allocation.get("line") != line:
			continue
		if classes and allocation.get("discount_class") not in classes:
			continue
		label = allocation.get("code") or allocation.get("title")
		amounts[label] = amounts.get(label, 0) + flt(allocation.get("amount"))
	return [{"label": label, "amount": flt(amount, 2)} for label, amount in amounts.items()]


# //// Neoffice — a code says a sum with the tax in it: beside a discount of the net total, the field holds it without
# //// (neo_pricing.add_the_codes). What is read adds up with what the code says.
def get_discount_as_read(doc) -> float:
	discount, held = flt(doc.get("discount_amount")), flt(doc.get("custom_code_order_discount"))
	if not held:
		return discount
	given = sum(row["amount"] for row in get_discount_rows(get_allocations(doc), ("Order",)))
	return flt(discount - held + given, 2)


def get_order_discount_rows(doc) -> list[dict]:
	rows = get_discount_rows(get_allocations(doc), ("Order",))
	card = get_gift_card_rows(doc)  # //// Neoffice — the card's own line (commera_loyalty)
	# A discount ERPNext gave on its own, such as a Pricing Rule, has no allocation to name it.
	# //// Neoffice — `get_discount_as_read`: upstream takes the field, which holds the code without its tax
	other = flt(get_discount_as_read(doc) - sum(row["amount"] for row in [*rows, *card]), 2)
	if other > 0:
		rows = [*rows, {"label": None, "amount": other}]
	# //// Neoffice — then the points and the card, in the order they pay (commera_loyalty)
	return [*rows, *get_points_discount_rows(doc), *card]


def get_price_discount_rows(doc) -> list[dict]:
	# Includes line and order discounts so a list-price summary adds up.
	return get_discount_rows(get_allocations(doc), ("Product",)) + get_order_discount_rows(doc)
