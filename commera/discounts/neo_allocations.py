# //// Neoffice — added file (no upstream equivalent)
"""What a document's discount is said to be. A code says a sum with the tax in it: beside a discount of the net total, the
field holds it without (neo_pricing.add_the_codes)."""

from frappe.utils.data import flt

from commera.discounts import allocations  # the module: it reads this one


def get_discount_as_read(doc) -> float:
	"""The discount, adding up with what its codes say."""
	discount, held = flt(doc.get("discount_amount")), flt(doc.get("custom_code_order_discount"))
	if not held:
		return discount
	rows = allocations.get_discount_rows(allocations.get_allocations(doc), ("Order",))
	return flt(discount - held + sum(row["amount"] for row in rows), 2)
