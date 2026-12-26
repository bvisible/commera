import frappe
from frappe import _  # //// Neoffice

from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # //// Neoffice
from commera.orders.status import update_so_status_from_related_doc


def on_trash(doc, method=None):
	frappe.db.set_value("Storefront Analytics Event", {"order_id": doc.name}, "order_id", None)
	forget_the_order(doc.name)  # //// Neoffice


# //// Neoffice — added function: Frappe gives the number of the last order again once it is deleted, and a payment names
# //// its order by that number alone (our field, a text). The next order read as paid with the money of the first customer.
def forget_the_order(name: str):
	"""A word no order bears takes the place of the number: emptied, the money would be tied to no order, and
	refunds.require_no_loose_money refuses to cancel or give back any other order of the customer."""
	mark = _("{0} (deleted)").format(name)
	for entry in frappe.get_all("Payment Entry", filters={SALES_ORDER_FIELD: name}, pluck="name"):
		frappe.db.set_value("Payment Entry", entry, SALES_ORDER_FIELD, mark, update_modified=False)
		text = _("This payment was booked for order {0}, which was deleted.").format(name)
		frappe.get_doc("Payment Entry", entry).add_comment("Info", text)


def on_update_after_submit(doc, method=None):
	update_so_status_from_related_doc(doc, method)


def on_change(doc, method=None):
	if doc.has_value_changed("status") and "Closed" in (doc.status, doc.get_value_before_save("status")):
		update_so_status_from_related_doc(doc, method)
