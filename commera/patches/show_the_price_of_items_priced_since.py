# //// Neoffice — added file (no upstream equivalent)
import frappe

from commera.webshop_catalog.storefront import PRICE_ON_REQUEST_FIELD, get_shop_prices, has_item_field


def execute():
	"""An item on request showed its price as soon as the shop had one; the choice now wins. The items flagged so far were
	flagged for want of a price: those priced since go on showing it."""
	if not has_item_field(PRICE_ON_REQUEST_FIELD):
		return
	flagged = frappe.get_all("Item", filters={PRICE_ON_REQUEST_FIELD: 1}, pluck="name")
	priced = sorted(set(get_shop_prices(flagged).values())) if flagged else []
	if priced:
		frappe.db.set_value(
			"Item", {"name": ["in", priced]}, PRICE_ON_REQUEST_FIELD, 0, update_modified=False
		)
