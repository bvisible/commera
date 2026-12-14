# //// Neoffice — added file (no upstream equivalent)
"""Stock as the webshop counted it, each part behind its own key: a group warehouse, the sales unit, expired batches, backorder.

`commera.utils.get_available_stocks` hands its single-warehouse reading to `get_available_stocks` here when any part is on.
"""

from contextlib import contextmanager

import frappe
from frappe.query_builder import DocType
from frappe.utils import cint, create_batch, cstr, flt, today

from commera.webshop_catalog.keys import is_on

IN_CLAUSE_CHUNK_SIZE = 1000
PARTS = ("stock_group", "stock_uom_factor", "stock_expired_batches", "backorder")


def is_active() -> bool:
	return any(is_on(name) for name in PARTS)


def get_available_stocks(item_codes, warehouse, get_warehouse_stocks) -> dict:
	"""Same answer as Commera's own, for the parts this site has switched on.

	`get_warehouse_stocks(item_codes, warehouse)` is Commera's reading of one exact warehouse.
	"""
	if not item_codes:
		return {}
	item_codes = list(dict.fromkeys(cstr(item_code) for item_code in item_codes))
	warehouse = warehouse or "website_warehouse"

	quantities = dict.fromkeys(item_codes, 0.0)
	unlimited = dict.fromkeys(item_codes, 0)
	# A leaf in debt or a batch gone off must not eat what the other warehouses hold.
	floor_at_zero = is_on("stock_group") or is_on("stock_expired_batches")
	for leaf in get_leaf_warehouses(warehouse):
		leaf_stocks = get_warehouse_stocks(item_codes, leaf)
		expired = get_expired_batch_qtys(item_codes, leaf) if is_on("stock_expired_batches") else {}
		for item_code in item_codes:
			quantity = flt(leaf_stocks[item_code]["stock_qty"]) - expired.get(item_code, 0)
			quantities[item_code] += max(0, quantity) if floor_at_zero else quantity
			unlimited[item_code] = leaf_stocks[item_code]["unlimited"]

	factors = get_sales_unit_factors(item_codes) if is_on("stock_uom_factor") else {}
	backorder_codes = get_backorder_item_codes(item_codes) if is_on("backorder") else set()

	stocks = {}
	for item_code in item_codes:
		quantity = quantities[item_code] / factors.get(item_code, 1)
		stocks[item_code] = {
			"stock_qty": quantity,
			"in_stock": int(bool(unlimited[item_code]) or quantity > 0),
			"unlimited": unlimited[item_code],
		}
		if item_code in backorder_codes:
			stocks[item_code].update({"in_stock": 1, "unlimited": 1, "backorder": 1})
	return stocks


def get_leaf_warehouses(warehouse: str) -> list[str]:
	"""The warehouse itself, or every warehouse below it when it is a group and the part is on."""
	if not is_on("stock_group") or not frappe.db.get_value("Warehouse", warehouse, "is_group"):
		return [warehouse]
	from erpnext.stock.doctype.warehouse.warehouse import get_child_warehouses

	return frappe.get_all(
		"Warehouse", filters={"name": ["in", get_child_warehouses(warehouse)], "is_group": 0}, pluck="name"
	)


def get_sales_unit_factors(item_codes) -> dict[str, float]:
	"""Stock units in one sales unit, for the items sold in a unit other than their stock unit."""
	item, detail = DocType("Item"), DocType("UOM Conversion Detail")
	factors = {}
	for item_code_chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		rows = (
			frappe.qb.from_(item)
			.join(detail)
			.on((detail.parent == item.name) & (detail.parenttype == "Item") & (detail.uom == item.sales_uom))
			.select(item.name.as_("item_code"), detail.conversion_factor)
			.where(item.name.isin(item_code_chunk) & (item.sales_uom != item.stock_uom))
		).run(as_dict=True)
		factors.update(
			{row.item_code: flt(row.conversion_factor) for row in rows if flt(row.conversion_factor)}
		)
	return factors


def get_expired_batch_qtys(item_codes, warehouse: str) -> dict[str, float]:
	"""Quantity per item held in batches that expire today or earlier, in one warehouse."""
	from erpnext.stock.doctype.batch.batch import get_batch_qty

	batches = []
	for item_code_chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		batches += frappe.get_all(
			"Batch",
			filters={"item": ["in", item_code_chunk], "expiry_date": ["<=", today()]},
			fields=["name", "item"],
		)

	expired = {}
	with as_administrator():
		for batch in batches:
			# Without `for_stock_levels` ERPNext leaves expired batches out, which is the opposite of what is needed.
			quantity = flt(get_batch_qty(batch_no=batch.name, warehouse=warehouse, for_stock_levels=True))
			if quantity > 0:
				expired[batch.item] = expired.get(batch.item, 0) + quantity
	return expired


def get_backorder_item_codes(item_codes) -> set[str]:
	"""Items that can be ordered beyond their stock: every item when the shop allows it, else the flagged ones."""
	if has_field("Commera Settings", "custom_allow_items_not_in_stock") and cint(
		frappe.db.get_single_value("Commera Settings", "custom_allow_items_not_in_stock")
	):
		return set(item_codes)
	if not has_field("Item", "custom_on_backorder"):
		return set()
	flagged = set()
	for item_code_chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		flagged.update(
			frappe.get_all(
				"Item", filters={"name": ["in", item_code_chunk], "custom_on_backorder": 1}, pluck="name"
			)
		)
	return flagged


def has_field(doctype: str, fieldname: str) -> bool:
	return bool(frappe.get_meta(doctype).has_field(fieldname))


@contextmanager
def as_administrator():
	"""ERPNext's batch quantities check `select` on Batch, which a shopper does not hold."""
	user = frappe.session.user
	frappe.set_user("Administrator")  # nosemgrep: security.frappe-setuser
	try:
		yield
	finally:
		frappe.set_user(user)  # nosemgrep: security.frappe-setuser
