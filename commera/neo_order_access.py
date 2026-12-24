# //// Neoffice — added file (no upstream equivalent)
"""Who may open an order: every contact of the customer it was made for."""

import frappe
from frappe.query_builder import DocType

from commera import order_access as upstream


# A gift card's code is money: who typed the order at the desk owns it, and is not its buyer.
def is_read_by_buyer(order_name: str | int, access: str | None) -> bool:
	from commera.core import get_cached_portal_customer

	if access != upstream.OWNER_ACCESS:
		return access in (upstream.FULL_ACCESS, upstream.CUSTOMER_ACCESS)
	user = frappe.session.user
	if frappe.db.get_value("User", user, "user_type") != "System User":
		return True
	return frappe.db.get_value("Sales Order", order_name, "customer") == get_cached_portal_customer(user)


def is_customers_order(order) -> bool:  # see CUSTOMER_ACCESS
	user = frappe.session.user
	if user == "Guest":
		return False
	sales_order = DocType("Sales Order")
	return bool(
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where((sales_order.name == order.name) & get_customer_order_condition(user))
		.run()
	)


def get_customer_order_condition(user: str):
	"""Submitted orders of the customers the portal links this account to: what ERPNext's /orders
	listed, an order taken at the office among them. The same rule, so the same rights as before."""
	sales_order = DocType("Sales Order")
	customers = get_portal_customers(user)
	if not customers:
		return sales_order.name.isnull()
	return (
		sales_order.customer.isin(customers)
		& (sales_order.docstatus == 1)
		& is_not_a_placeholder(sales_order)
	)


def get_portal_customers(user: str, doctype: str = "Sales Order") -> list[str]:
	"""The customers whose portal names this account, by ERPNext's own rule for `doctype`."""
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "Website User":
		return []
	from erpnext.controllers.website_list_for_contact import get_customers_suppliers

	return get_customers_suppliers(doctype, user)[0] or []


def is_not_a_placeholder(sales_order):  # see PLACEHOLDER_PREFIX
	return ~sales_order.name.like(f"{upstream.PLACEHOLDER_PREFIX}%")


def set_default_payment_mode(sales_order, method=None):
	"""A new order is cash on delivery until a checkout says otherwise, as upstream's field default
	made it. A column default would also claim every order placed before Commera (customizations.py).
	Only a mode nobody set: an order with nothing to pay is placed with an empty one, and is not paid at the door."""
	if sales_order.get("custom_ecommerce_payment_mode") is None:
		sales_order.custom_ecommerce_payment_mode = "COD"
