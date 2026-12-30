# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe.query_builder.functions import Coalesce  # //// Neoffice — see is_webshop_order

from commera.neo_order_access import is_no_exchange, is_not_a_placeholder  # //// Neoffice — as above
from commera.sdk import STORE_ORDER_TYPE


def get_permitted_orders_query(fields: list, **kwargs):
	"""A Sales Order query narrowed to the rows the session user may read, User Permissions included."""
	return frappe.qb.get_query("Sales Order", fields=fields, ignore_permissions=False, **kwargs)


def is_webshop_order(sales_order):
	"""Drafts count: a COD order is placed as a draft and is real revenue; only cancelled orders are out."""
	# //// Neoffice — the ONE definition of a sale, read by Home, Orders, Analytics and the customer screens
	# //// (it was two copies, in api/admin/orders.py and analytics/queries.py, and the two screens gave two
	# //// revenues for the same days). An order cancelled by a credit note stays submitted, so its status is
	# //// read too; a draft the old shop raised a payment on was never placed (order_access.py).
	return (
		(sales_order.docstatus < 2)
		& (Coalesce(sales_order.custom_ecommerce_status, "") != "Cancelled")
		& (sales_order.order_type == STORE_ORDER_TYPE)
		& is_not_a_placeholder(sales_order)
		& is_no_exchange(sales_order)  # //// Neoffice — its price was counted with the first item
	)
