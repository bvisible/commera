# //// Neoffice — added file (no upstream equivalent)
import frappe


def execute():
	"""The carts that exist are the main shop's."""
	frappe.db.sql("update `tabCommera Cart` set shop = '' where shop is null")
