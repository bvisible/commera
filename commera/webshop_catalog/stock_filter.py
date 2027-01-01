# //// Neoffice — added file (no upstream equivalent)
"""The shop's "In stock" filter: the products with at least one size a shopper can buy, counted exactly as
the cards count it (warehouse, reservations, and the webshop's way of counting stock)."""

import frappe
from frappe.query_builder import DocType
from frappe.utils.data import cstr


def is_asked(filters) -> bool:
	"""Whether this listing is narrowed to what is in stock, as the shopper asked."""
	return bool(filters and filters.get("in_stock"))


def page_is_in_stock(page):
	"""The criterion on a page: it is published and has a buyable size."""
	found = get_stock_split()
	if "out" in found:
		return (page.is_published == 1) & page.name.notin(found["out"] or [""])
	return page.name.isin(found["in"] or [""])


def get_stock_split() -> dict[str, list[str]]:
	"""`{"in": [pages with a buyable size]}`, or `{"out": [the other published pages]}` when they are fewer: every query of
	the list carries these names. Kept until the stock or the catalogue changes."""
	from commera.platform.store_config import get_ecommerce_warehouse
	from commera.storefront.cache import get_epoch_cached

	warehouse = get_ecommerce_warehouse()
	return get_epoch_cached(
		"in_stock_products",
		(warehouse, "split"),
		("stock", "catalog"),
		lambda: split_by_stock(warehouse),
		ttl=300,
	)


def split_by_stock(warehouse: str) -> dict[str, list[str]]:
	from commera.catalog.stock import get_available_stocks

	product, size = DocType("Style Attribute Variant"), DocType("Color Size Item")
	rows = (
		frappe.qb.from_(product)
		.left_join(size)
		.on((size.parent == product.name) & (size.parenttype == "Style Attribute Variant"))
		.select(product.name, size.item_code)
		.where(product.is_published == 1)
	).run()
	stocks = get_available_stocks([item_code for _name, item_code in rows if item_code], warehouse)
	buyable = {name for name, item_code in rows if stocks.get(cstr(item_code), {}).get("in_stock")}
	others = {name for name, _item_code in rows} - buyable
	return {"out": sorted(others)} if len(others) < len(buyable) else {"in": sorted(buyable)}
