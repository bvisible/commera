# //// Neoffice — added file (no upstream equivalent)
"""What a document's discount is said to be. A code says a sum with the tax in it: beside a discount of the net total, the
field holds it without (neo_pricing.add_the_codes)."""

from frappe.utils.data import cint, flt

from commera.commera_loyalty.cart import ADDED
from commera.discounts import allocations  # the module: it reads this one


def get_discount_as_read(doc) -> float:
	"""The discount, adding up with what its codes say."""
	discount, held = flt(doc.get("discount_amount")), flt(doc.get("custom_code_order_discount"))
	if held:
		rows = allocations.get_discount_rows(allocations.get_allocations(doc), ("Order",))
		discount = flt(discount - held + sum(row["amount"] for row in rows), 2)
	tax = get_tax_taken_off(doc)
	return flt(discount - tax, 2) if tax else discount


def say_the_codes(doc, rows: list[dict]) -> list[dict]:
	"""The codes of an order, before the tax as the rest of its discount is."""
	tax = get_tax_taken_off(doc)
	if not rows or not tax:
		return rows
	discount = get_discount_as_read(doc) - flt(doc.get(ADDED))  # a card says the whole sum it takes
	left = flt(sum(row["amount"] for row in rows) * discount / (discount + tax), 2)
	said = []
	for row in rows[:-1]:
		said.append({**row, "amount": flt(row["amount"] * discount / (discount + tax), 2)})
		left = flt(left - said[-1]["amount"], 2)
	return [*said, {**rows[-1], "amount": left}]


def get_confirmed_discounts(order) -> list[dict]:
	"""The discounts of an order on the page that confirms it, the one no code names too. Points and a card have their own."""
	rows = [row for row in allocations.get_order_discount_rows(order) if not row.get("kind")]
	return [
		*(row for row in allocations.get_allocations(order) if row.get("discount_class") != "Order"),
		*({"title": row["label"], "amount": row["amount"], "discount_class": "Order"} for row in rows),
	]


# Prices without their tax: the ERP counts a discount of the total with it. 97.29 off 972.90 is said 90.00 off 900.00, beside
# the tax after it, as on the invoice.


def get_tax_as_read(row, doc=None) -> float:
	"""A tax of the goods once the discount is off, as it is owed. On top of the prices, what a gift card pays stays in it:
	the line of the card says the whole sum it takes."""
	before, after = flt(row.get("tax_amount")), row.get("tax_amount_after_discount_amount")
	if after is None:
		return before
	card = 0 if cint(row.get("included_in_print_rate")) else get_card_share(doc)
	return flt(flt(after) + (before - flt(after)) * card, 2) if card else flt(after)


def get_tax_taken_off(doc) -> float:
	"""What the discount takes off the tax that the prices leave out: nothing for a discount of the net total."""
	return flt(sum(flt(row.get("tax_amount")) - get_tax_as_read(row, doc) for row in get_added_rows(doc)), 2)


def get_tax_paid_by_card(doc) -> float:
	after = "tax_amount_after_discount_amount"
	return flt(sum(get_tax_as_read(row, doc) - flt(row.get(after)) for row in get_added_rows(doc)), 2)


def get_added_rows(doc) -> list:
	if not flt(doc.get("discount_amount")):
		return []
	return [row for row in doc.get("taxes") or [] if not cint(row.get("included_in_print_rate"))]


def get_card_share(doc) -> float:
	discount = flt(doc.get("discount_amount")) if doc else 0
	return min(flt(doc.get(ADDED)) / discount, 1) if discount > 0 else 0
