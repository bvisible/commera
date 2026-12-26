# //// Neoffice — added file (no upstream equivalent)
"""Frappe gives the number of the last order again once it is deleted, and a payment names its order by that number alone (our
field, a text). The next order read as paid with the money of the first customer."""

import frappe
from frappe import _

from commera.commera_b2b.customizations import SALES_ORDER_FIELD


def forget_the_order(doc, method=None):
	"""A word no order bears takes the place of the number: emptied, the money would be tied to no order, and
	refunds.require_no_loose_money refuses to cancel or give back any other order of the customer."""
	mark = _("{0} (deleted)").format(doc.name)
	for entry in frappe.get_all("Payment Entry", filters={SALES_ORDER_FIELD: doc.name}, pluck="name"):
		frappe.db.set_value("Payment Entry", entry, SALES_ORDER_FIELD, mark, update_modified=False)
		text = _("This payment was booked for order {0}, which was deleted.").format(doc.name)
		frappe.get_doc("Payment Entry", entry).add_comment("Info", text)
