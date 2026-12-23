# //// Neoffice — added file (no upstream equivalent)
"""A payment refused for a right that only the desk has leaves its trace.

A buyer's payment reads the shop's documents (items, categories, price rules). One read that checks the reader's rights
refuses the payment: the buyer sees « User … does not have doctype access … for document Item Group », Frappe answers 403
and writes nothing, so the merchant never knows of the sale they lost and nobody knows which line asked. Seen on
23.12.2026: once for a discount on a category with others in it (`shop_discount.get_item_group_tree`), then twice more.
"""

from functools import wraps

import frappe


def keep_refused_right(function):
	"""Put it right above the `def` of a web method that takes a payment."""

	@wraps(function)
	def wrapper(*args, **kwargs):
		said = len(frappe.message_log)
		try:
			return function(*args, **kwargs)
		except frappe.PermissionError:
			# Our own refusals say nothing (the quote of someone else): only Frappe names the document it checked.
			if len(frappe.message_log) > said:
				# deferred: the refusal rolls this request back
				frappe.log_error(
					title="A payment was refused for a right only the desk has", defer_insert=True
				)
			raise

	return wrapper
