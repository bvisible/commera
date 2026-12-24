# //// Neoffice — added file (no upstream equivalent)
import frappe

from commera.webshop_catalog.storefront import get_shop_prices

# The Item held it then; patches/move_the_shops_fields_to_the_website_item.py takes it off.
PRICE_ON_REQUEST_FIELD = "custom_price_on_request"


def execute():
	"""An item on request showed its price as soon as the shop had one; the choice now wins. The items flagged so far were
	flagged for want of a price: those priced since go on showing it."""
	if not frappe.db.has_column("Item", PRICE_ON_REQUEST_FIELD):
		return
	flagged = frappe.get_all("Item", filters={PRICE_ON_REQUEST_FIELD: 1}, pluck="name")
	priced = sorted(set(get_shop_prices(flagged).values())) if flagged else []
	if priced:
		frappe.db.set_value(
			"Item", {"name": ["in", priced]}, PRICE_ON_REQUEST_FIELD, 0, update_modified=False
		)
