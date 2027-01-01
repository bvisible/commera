# //// Neoffice — added file (no upstream equivalent).
"""Refund on the order as its page asks for it, for the tests that go on with the payment it books."""

import frappe
from frappe.utils.data import flt

from commera.api.admin.refunds import create_order_refund
from commera.platform.compat import make_sales_return
from commera.platform.session import system_user_session


def create_refund_payment_entry(order_id, *args, **kwargs) -> str:
	return create_order_refund(order_id, *args, **kwargs)["payment_entry"]


def credit_pieces(sales_order, amount: float) -> str:
	"""The merchant's credit note for as many pieces of the order's one line as `amount` is worth. A second one can follow,
	which no note on a whole line allows: ERPNext counts its quantity as returned."""
	invoice = frappe.db.get_value(
		"Sales Invoice Item", {"sales_order": sales_order.name, "docstatus": 1}, "parent"
	)
	with system_user_session():
		note = make_sales_return(frappe.db.get_value("Sales Invoice", invoice, "return_against") or invoice)
		row = note.items[0]
		row.qty = -flt(amount / row.rate)
		note.set("items", [row])
		note.set("taxes", [])
		note.insert()
		note.submit()
	return note.name
