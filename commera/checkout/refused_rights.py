# //// Neoffice — added file (no upstream equivalent)
"""A payment refused for a right that only the desk has, or for a document that is gone, leaves its trace.

A buyer's payment reads the shop's documents (items, categories, price rules). One read that checks the reader's rights
refuses the payment: the buyer sees « User … does not have doctype access … for document Item Group », Frappe answers 403
and writes nothing, so the merchant never knows of the sale they lost and nobody knows which line asked. Seen on
23.12.2026 for a discount on a category with others in it (`shop_discount.get_item_group_tree`).

A category deleted by force under its items reads the same to the buyer: Frappe answers 403 on a missing document whose
type they may not read (`frappe.permissions.handle_does_not_exist_error`), and writes nothing either.
"""

from functools import wraps

import frappe


def is_named(missing: frappe.DoesNotExistError, given) -> bool:
	"""The buyer asked for that document themselves: an old link, not a sale lost."""
	return any(name in str(missing) for name in given if name and isinstance(name, str))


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
		except frappe.DoesNotExistError as missing:
			if missing.doctype and not is_named(missing, (*args, *kwargs.values())):
				frappe.log_error(title="A payment was refused for a document that is gone", defer_insert=True)
			raise

	return wrapper
