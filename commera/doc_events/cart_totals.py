# //// Neoffice — added file (no upstream equivalent)
"""The totals of an open cart: a discount larger than the price of its line stops at 0.00."""

from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals
from frappe.utils import flt


class CartTotals(calculate_taxes_and_totals):
	def calculate_item_values(self):
		"""ERPNext takes what is left of the discount off the other articles, then off the delivery. A line a colleague types under
		0 for an article without a price is a reduction of theirs: it stays."""
		super().calculate_item_values()
		if below := [item for item in self.doc.items if flt(item.rate) < 0 < flt(item.price_list_rate)]:
			for item in below:
				item.update({"discount_percentage": 100, "rate": 0})
			super().calculate_item_values()
