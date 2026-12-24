# //// Neoffice — added file (no upstream equivalent): upstream tells of an order on the phones of its own app only.
"""An order placed online rings the bell of whoever runs the shop, and the bell rings on the Neoffice app. No e-mail: the
addresses of the shop's notices are for what waits for an answer."""

import frappe
from frappe import _
from frappe.utils import flt, get_url

from commera.localization.formatter import email_money
from commera.neo_plugin_events import is_of_a_deleted_order
from commera.shop_notices import in_team_language, ring


@in_team_language()
def send(event) -> None:
	"""An `order_placed` handler. The event may come twice, the notice does not."""
	name = event.reference_name
	if not frappe.db.exists("Sales Order", name) or is_of_a_deleted_order(event.created_at, name):
		return
	order = frappe.get_doc("Sales Order", name)
	total = email_money(flt(order.rounded_total) or order.grand_total, order.currency)
	subject = _("New order {0}: {1}, {2}").format(name, order.customer_name or order.customer, total)
	ring(order.doctype, name, subject, link=get_url(f"/commera/orders/{name}"), once=True)
