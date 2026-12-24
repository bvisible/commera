# //// Neoffice — added file (no upstream equivalent)
"""« Spent » is money received, so a reseller who pays at 30 days would read 0. This is what they ordered since January, by
the totals the orders show, less what was given back (the card's part with it) or came back unpaid."""

from frappe.utils import flt, getdate

from commera.orders.neo_payments import read_credited_off
from commera.orders.packages import payable_total


def get_bought_this_year(lifetime_orders: list, paid_orders: dict) -> float:
	bought = 0.0
	placed = [row for row in lifetime_orders if getdate(row.transaction_date).year == getdate().year]
	# What its credit notes took off its invoice, less the points and the card put back on it: the order's total never
	# held the points, and `base_refunded` holds the card.
	came_back = read_credited_off([row.name for row in placed], own=True, whole=False)
	for row in placed:
		rate = flt(row.base_grand_total) / flt(row.grand_total) if flt(row.grand_total) else 1
		refunded = paid_orders[row.name].base_refunded if row.name in paid_orders else 0
		bought += flt((payable_total(row) - flt(came_back.get(row.name))) * rate, 2) - flt(refunded)
	return flt(bought, 2)
