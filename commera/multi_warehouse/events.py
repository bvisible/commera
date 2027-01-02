# //// Neoffice — added file (no upstream equivalent)
"""An order or an invoice that sells from a supplier's stock prepares the purchase, and the order says when it arrives.

The webshop hooked `procurement` to these three events; its hooks left with it, and an order went through without its
purchase (seen on 2027-01-02). While the webshop is installed its own hooks do the work: done twice, a receipt would
write its comment twice."""

import frappe

from commera.multi_warehouse import procurement
from commera.webshop_catalog.sources import get_engine


def on_order_submit(doc, method=None):
	if is_ours_to_do():
		procurement.process_sales_order(doc)


def on_invoice_submit(doc, method=None):
	if is_ours_to_do():
		procurement.process_sales_invoice(doc)


def on_receipt_submit(doc, method=None):
	if is_ours_to_do():
		procurement.notify_sales_orders_on_receipt(doc)


def is_ours_to_do() -> bool:
	return bool(get_engine()) and "webshop" not in frappe.get_installed_apps()
