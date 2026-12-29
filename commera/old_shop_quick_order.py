# //// Neoffice — added file (no upstream equivalent): the old shop's quick-order page, led to the shop's quick order.
"""webshop's page (www/quick-order) still calls `webshop.webshop.quick_order.api.add_lines` and `get_matrix`: hooks.py
overrides them with the two methods below. Where the shop's account is on they run the shop's quick order
(quick_order.py); on a site that has no such account, webshop's own methods answer, as before.

Dies with webshop's page: once no site draws it, hooks.py loses its two overrides and this file goes."""

import frappe

from commera import account_menu, guest_gates, quick_order
from commera.api.storefront import rate_limited_guest_api
from commera.webshop_catalog import takeover


@rate_limited_guest_api("POST", limit=600, seconds=60 * 60)
def add_lines(lines=None):
	"""Takes the place of `webshop.webshop.quick_order.api.add_lines` (hooks.py)."""
	if account_menu.shop_account_is_on():
		return quick_order.add_lines(lines)
	if not takeover.is_serving():
		guest_gates.refuse("moved")  # its cart is read by nobody any more
	from webshop.webshop.quick_order import api as old_quick_order

	return old_quick_order.add_lines(lines)


@rate_limited_guest_api("POST", limit=600, seconds=60 * 60)
def get_matrix(template=None):
	"""Takes the place of `webshop.webshop.quick_order.api.get_matrix` (hooks.py)."""
	if account_menu.shop_account_is_on():
		return quick_order.get_matrix(template)
	from webshop.webshop.quick_order import api as old_quick_order

	return old_quick_order.get_matrix(template)


def is_offered() -> bool:
	"""Whether the old shop offers its quick order (its own rule): none where webshop is not installed."""
	if "webshop" not in frappe.get_installed_apps():
		return False
	from webshop.webshop.quick_order.api import quick_order_offered

	return quick_order_offered()
