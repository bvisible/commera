# //// Neoffice — added file (no upstream equivalent)
"""The shop's "In stock" filter: the products with at least one size a shopper can buy, counted exactly as
the cards count it (warehouse, reservations, and whatever stock part is switched on)."""

import frappe
from frappe.query_builder import DocType
from frappe.utils.data import cstr

from commera.webshop_catalog.keys import is_on


def is_asked(filters) -> bool:
	"""Whether this listing is narrowed to what is in stock: asked by the shopper, and switched on."""
	return bool(filters and filters.get("in_stock")) and is_on("stock_filter")


def get_in_stock_products() -> list[str]:
	"""Published products with a buyable size. Kept until the stock or the catalogue changes."""
	from commera.plugin_events import get_ecommerce_warehouse
	from commera.storefront_cache import get_epoch_cached

	warehouse = get_ecommerce_warehouse()
	return get_epoch_cached(
		"in_stock_products",
		(warehouse,),
		("stock", "catalog"),
		lambda: find_in_stock_products(warehouse),
		ttl=300,
	)


def find_in_stock_products(warehouse: str) -> list[str]:
	from commera.utils import get_available_stocks

	product, size = DocType("Style Attribute Variant"), DocType("Color Size Item")
	rows = (
		frappe.qb.from_(product)
		.inner_join(size)
		.on((size.parent == product.name) & (size.parenttype == "Style Attribute Variant"))
		.select(product.name, size.item_code)
		.where(product.is_published == 1)
	).run()
	stocks = get_available_stocks([item_code for _name, item_code in rows], warehouse)
	return sorted({name for name, item_code in rows if stocks.get(cstr(item_code), {}).get("in_stock")})
