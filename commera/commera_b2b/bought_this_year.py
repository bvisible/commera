# //// Neoffice — added file (no upstream equivalent)
"""« Spent » is money received, so a reseller who pays at 30 days would read 0. This is what they ordered since January, by
the totals the orders show, less what was given back."""

from frappe.utils import flt, getdate

from commera.orders.packages import payable_total


def get_bought_this_year(lifetime_orders: list, paid_orders: dict) -> float:
	bought = 0.0
	for row in lifetime_orders:
		if getdate(row.transaction_date).year != getdate().year:
			continue
		rate = flt(row.base_grand_total) / flt(row.grand_total) if flt(row.grand_total) else 1
		refunded = paid_orders[row.name].base_refunded if row.name in paid_orders else 0
		bought += flt(payable_total(row) * rate, 2) - flt(refunded)
	return flt(bought, 2)
