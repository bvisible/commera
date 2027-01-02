# //// Neoffice — added file (no upstream equivalent)
"""Stock as the webshop counted it: a group warehouse, the sales unit, expired batches, backorder.

`commera.catalog.stock.get_available_stocks` hands its single-warehouse reading to `get_available_stocks` here.
"""

from contextlib import contextmanager
from math import floor

import frappe
from frappe.query_builder import DocType
from frappe.query_builder.functions import Sum
from frappe.utils import cint, create_batch, cstr, flt, today

from commera.sdk import STORE_ORDER_TYPE
from commera.webshop_catalog import sources

IN_CLAUSE_CHUNK_SIZE = 1000


def get_available_stocks(item_codes, warehouse, get_warehouse_stocks, *, whole_units=True) -> dict:
	"""Same answer as Commera's own, counted the webshop's way.

	`get_warehouse_stocks(item_codes, warehouse)` is Commera's reading of one exact warehouse. `whole_units`: only the
	sales units the shelf holds entirely, for 5 pieces make no box of 12.
	"""
	if not item_codes:
		return {}
	item_codes = list(dict.fromkeys(cstr(item_code) for item_code in item_codes))
	warehouse = warehouse or "website_warehouse"

	quantities = dict.fromkeys(item_codes, 0.0)
	unlimited = dict.fromkeys(item_codes, 0)
	# A leaf in debt or a batch gone off must not eat what the other warehouses hold, but for what the shop owes there.
	leaves = get_leaf_warehouses(warehouse)
	for leaf in leaves:
		leaf_stocks = get_warehouse_stocks(item_codes, leaf)
		free = count_free_units(item_codes, leaf, leaf_stocks)
		in_debt = [code for code in item_codes if free[code] < 0] if len(leaves) > 1 else []
		owed = get_owed_to_shoppers(in_debt, leaf)
		for item_code in item_codes:
			quantities[item_code] += max(free[item_code], -owed.get(item_code, 0))
			unlimited[item_code] = leaf_stocks[item_code]["unlimited"]

	factors = get_sales_unit_factors(item_codes)
	backorder_codes = get_backorder_item_codes(item_codes)

	stocks = {}
	for item_code in item_codes:
		factor = factors.get(item_code, 1)
		quantity = max(0, quantities[item_code]) / factor
		if whole_units and factor != 1:
			quantity = floor(flt(quantity, 6))
		stocks[item_code] = {
			"stock_qty": quantity,
			"in_stock": int(bool(unlimited[item_code]) or quantity > 0),
			"unlimited": unlimited[item_code],
		}
		if item_code in backorder_codes:
			stocks[item_code].update({"in_stock": 1, "unlimited": 1, "backorder": 1})
	if warehouse == sources.get_shop_warehouse():
		count_every_source(stocks)
	count_bundles(stocks, warehouse, get_warehouse_stocks)
	return stocks


def count_free_units(item_codes: list, leaf: str, leaf_stocks: dict) -> dict[str, float]:
	"""{item: stock units} one warehouse can sell, of what Commera's reading of it says: below zero when it owes more than it holds."""
	expired = get_expired_batch_qtys(item_codes, leaf)
	held = get_held_for_other_lines(item_codes, leaf)
	return {
		code: flt(leaf_stocks[code]["stock_qty"]) - expired.get(code, 0) - held.get(code, 0)
		for code in item_codes
	}


def has_order_keys() -> bool:
	"""False where Commera is installed but its shop was never opened: an order has no access key there (the field comes with the
	shop, commera/customizations.py), so none waits to be confirmed. Webshop still reads its stock through this app."""
	return frappe.db.has_column("Sales Order", "custom_order_access_key")


def get_held_units(item_codes: list, warehouse: str) -> dict[str, float]:
	"""{item: stock units} the orders not confirmed yet hold in one warehouse."""
	from commera.catalog.stock import get_held_qtys  # which imports this module

	return get_held_qtys(item_codes, warehouse) if has_order_keys() else {}


def get_owed_to_shoppers(item_codes: list, warehouse: str, but_for: str | None = None) -> dict[str, float]:
	"""{item: stock units} the orders of the shop, open or not confirmed yet, wait for in one warehouse, a bundle's parts included and
	the order `but_for` left out. An order names one warehouse of a group (order_warehouses.py): what this one lacks comes from the
	others, which must not sell it again. One that is a stock of its own is supplied on its own."""
	from commera.catalog.stock import is_unconfirmed_order  # which imports this module

	engine = sources.get_engine() if item_codes else None
	if not item_codes or (engine and engine.get_source_for_warehouse(warehouse)):
		return {}
	order, line, part = DocType("Sales Order"), DocType("Sales Order Item"), DocType("Packed Item")
	waiting = (line.qty - line.delivered_qty) / line.qty
	is_confirmed = (order.docstatus == 1) & order.status.notin(["On Hold", "Closed"])
	is_open = (
		(order.order_type == STORE_ORDER_TYPE)
		& ((is_confirmed | is_unconfirmed_order(order)) if has_order_keys() else is_confirmed)
		& (order.name != (but_for or ""))
		& (line.qty > line.delivered_qty)
		& (line.delivered_by_supplier == 0)
	)
	orders = frappe.qb.from_(line).join(order).on(order.name == line.parent)
	parts = orders.join(part).on(
		(part.parent_detail_docname == line.name) & (part.parenttype == "Sales Order")
	)
	owed = {}
	for query, row, quantity in ((orders, line, line.stock_qty), (parts, part, part.qty)):
		found = (
			query.select(row.item_code, Sum(quantity * waiting))
			.where(is_open & row.item_code.isin(item_codes) & (row.warehouse == warehouse))
			.groupby(row.item_code)
		).run()
		for item_code, units in found:
			owed[cstr(item_code)] = owed.get(cstr(item_code), 0) + flt(units)
	return owed


def lock_order_units(sales_order: str, needed: dict, lock_free_qtys) -> dict:
	"""{(warehouse, item): stock units} there for the lines of an order not confirmed yet, which need `needed` of them.

	`lock_free_qtys(sales_order, keys)` is Commera's reading of exact warehouses, under lock. What sells beyond its stock, or from
	a number the supplier sends, is never short; a line taken out of a group counts on all of it (order_warehouses.py)."""
	on_backorder = get_backorder_item_codes(list({item_code for _name, item_code in needed}))
	pools = {name: get_warehouses_sold_as_one(name) for name, _item_code in needed}
	keys = {(leaf, item_code) for name, item_code in needed for leaf in pools[name]}
	free = lock_free_qtys(sales_order, keys) if keys else {}
	units = {}
	for name, item_code in needed:
		if item_code in on_backorder or not pools[name]:
			units[name, item_code] = needed[name, item_code]
			continue
		units[name, item_code] = 0
		for leaf in pools[name]:
			left = free[leaf, item_code]
			if left < 0 and len(pools[name]) > 1:
				left = max(left, -get_owed_to_shoppers([item_code], leaf, sales_order).get(item_code, 0))
			# The other lines of the order take from the same group.
			units[name, item_code] += left - (needed.get((leaf, item_code), 0) if leaf != name else 0)
	return units


def get_warehouses_sold_as_one(warehouse: str) -> list[str]:
	"""The warehouses a line that names this one is supplied from: every one of the group the shop, or one of its stocks, sells it
	from. None for a stock whose quantity is a number on the item: no warehouse holds it."""
	engine = sources.get_engine()
	stocks = engine.get_source_map() if engine else {}
	if source := stocks.get(warehouse):
		return [] if source.get("stock_basis") == "Item Field" else [warehouse]
	for name in (sources.get_shop_warehouse(), *stocks):
		leaves = get_store_warehouses(name)
		if warehouse in leaves:
			return leaves
	return [warehouse]


def get_card_availability(item) -> frappe._dict:
	"""{in_stock, stock_qty} of a website item as its product card says it, which the desk's stock status counts too.

	`item` carries item_code, and may carry website_warehouse and on_backorder. An item on backorder is never counted in
	stock; one kept out of stock is in stock, unless it is a bundle whose parts are not; a stock item counts the sources
	the shop sells it from when there are several, its warehouse otherwise, and nothing when it has none."""
	# //// Neoffice — the answer of webshop's get_web_item_stock_availability, from Commera's own count: the theme's
	# //// stock status asks it through the hook `shop_availability_provider` (neoffice_theme.stock._shop_availability).
	from commera.catalog.stock import get_available_stocks as count_stock

	availability = frappe._dict(in_stock=False, stock_qty=0)
	if item.get("on_backorder"):
		return availability
	item_code, warehouse = item.get("item_code"), item.get("website_warehouse")
	if not frappe.get_cached_value("Item", item_code, "is_stock_item"):
		availability.in_stock = are_parts_in_stock(item_code, warehouse, count_stock) if warehouse else True
		return availability
	if not warehouse:
		return availability
	engine = sources.get_engine()
	aggregate = engine.get_aggregate_stock(item_code) if engine else None
	if aggregate is not None:
		availability.update(in_stock=aggregate.in_stock, stock_qty=aggregate.stock_qty)
		return availability
	# The card says "in stock" from the quantity alone: an item that may be ordered beyond its stock is marked on
	# backorder on its website item (handled above), and the count's own in_stock flag also says yes for it.
	stock_qty = flt(count_stock([item_code], warehouse)[cstr(item_code)]["stock_qty"])
	availability.update(in_stock=int(stock_qty > 0), stock_qty=stock_qty)
	return availability


def are_parts_in_stock(item_code: str, warehouse: str, count_stock) -> bool:
	"""A product bundle sells while every one of its parts is in stock in the item's warehouse; anything else kept
	out of stock sells as long as it is published."""
	parts = get_bundle_parts([item_code]).get(item_code)
	if not parts:
		return True
	found = count_stock([code for code, _qty in parts], warehouse)
	return all(found[code]["in_stock"] for code, _qty in parts)


def count_bundles(stocks: dict, warehouse: str, get_warehouse_stocks):
	"""A bundle keeps no stock of its own: there are as many as its scarcest part allows."""
	bundles = get_bundle_parts(list(stocks))
	if not bundles:
		return
	codes = [code for parts in bundles.values() for code, _qty in parts]
	found = get_available_stocks(codes, warehouse, get_warehouse_stocks, whole_units=False)
	# A bundle counts its parts in their stock unit, and `found` in the unit each is sold in: a box of 6 is 6 of them.
	factors = get_sales_unit_factors(codes)
	for item_code, parts in bundles.items():
		counted = [
			flt(found[code]["stock_qty"] * factors.get(code, 1), 6) // qty
			for code, qty in parts
			if not found[code]["unlimited"]
		]
		if counted:
			quantity = max(0, min(counted))
			stocks[item_code] = {"stock_qty": quantity, "in_stock": int(quantity > 0), "unlimited": 0}


def get_bundle_parts(item_codes: list) -> dict[str, list]:
	"""(part, quantity in one bundle) per bundle among `item_codes`."""
	filters = {"new_item_code": ["in", item_codes]}
	if has_field("Product Bundle", "disabled"):
		filters["disabled"] = 0
	fields = ["name", "new_item_code"]
	bundles = dict(frappe.get_all("Product Bundle", filters=filters, fields=fields, as_list=True))
	if not bundles:
		return {}
	rows = frappe.get_all(
		"Product Bundle Item",
		filters={"parent": ["in", list(bundles)]},
		fields=["parent", "item_code", "qty"],
		order_by="idx asc",
	)
	parts = {}
	for row in rows:
		if flt(row.qty) > 0:
			parts.setdefault(bundles[row.parent], []).append((cstr(row.item_code), flt(row.qty)))
	return parts


def get_held_for_other_lines(item_codes: list, warehouse: str) -> dict[str, float]:
	"""Goods reserved here for an order line that stays on another warehouse: the Bin counts them there."""
	entry, line = DocType("Stock Reservation Entry"), DocType("Sales Order Item")
	rows = (
		frappe.qb.from_(entry)
		.join(line)
		.on(line.name == entry.voucher_detail_no)
		.select(entry.item_code, Sum(entry.reserved_qty - entry.delivered_qty).as_("held"))
		.where(
			entry.item_code.isin(item_codes)
			& (entry.warehouse == warehouse)
			& (line.warehouse != entry.warehouse)
			& (entry.docstatus == 1)
			& (entry.voucher_type == "Sales Order")
			& entry.status.notin(["Delivered", "Cancelled"])
		)
		.groupby(entry.item_code)
	).run(as_dict=True)
	return {cstr(row.item_code): flt(row.held) for row in rows}


def count_every_source(stocks: dict):
	"""A shop that sells from the store and from a supplier: the product's stock is what both hold."""
	if not sources.get_engine():
		return
	# Reading the sources of one item takes nine queries: only the items a source may exist for are read.
	with_sources = sources.get_items_with_sources(
		[code for code, stock in stocks.items() if not stock["unlimited"]]
	)
	for item_code, stock in stocks.items():
		if stock["unlimited"] or item_code not in with_sources:
			continue
		if item_sources := sources.get_item_sources(cstr(item_code)):
			quantity = sum(flt(source.stock_qty) for source in item_sources)
			stock.update({"stock_qty": quantity, "in_stock": int(quantity > 0)})
			if source := get_offered_source(item_sources):
				stock["source"] = source


def get_offered_source(item_sources: list) -> dict | None:
	"""The stock a page offers first when it lets the shopper choose: what a card says of the product is said of it."""
	if len(item_sources) < 2:
		return None
	first = next((source for source in item_sources if flt(source.stock_qty) > 0), None)
	return first and {
		"quantity": flt(first.stock_qty),
		"from_supplier": bool(first.is_supplier_source),
		"days": cint(first.lead_days),
	}


def get_leaf_warehouses(warehouse: str) -> list[str]:
	"""The warehouse itself, or every warehouse below it when it is a group."""
	if not frappe.db.get_value("Warehouse", warehouse, "is_group"):
		return [warehouse]
	from erpnext.stock.doctype.warehouse.warehouse import get_child_warehouses

	return frappe.get_all(
		"Warehouse", filters={"name": ["in", get_child_warehouses(warehouse)], "is_group": 0}, pluck="name"
	)


def get_store_warehouses(shop: str | None) -> list[str]:
	"""The warehouses whose stock is the store's: the one set, or every one under it when it is a group."""
	return (get_leaf_warehouses(shop) or [shop]) if shop else []


def get_shop_bins(warehouses: list):
	"""Bin as the store reads it, to join on: one row per item, summed over its warehouses."""
	bins = DocType("Bin")
	return (
		frappe.qb.from_(bins)
		.select(
			bins.item_code,
			Sum(bins.actual_qty).as_("actual_qty"),
			Sum(bins.reserved_qty).as_("reserved_qty"),
		)
		.where(bins.warehouse.isin(warehouses))
		.groupby(bins.item_code)
	).as_("shop_bins")


def get_shop_held(warehouses: list):
	"""What the orders not confirmed yet hold of the store, to join on beside its bins: one row per item, over its warehouses."""
	from commera.catalog.stock import get_held_lines_query  # which imports this module

	line = DocType("Sales Order Item")
	return (
		get_held_lines_query()
		.select(line.item_code, Sum(line.stock_qty).as_("stock_qty"))
		.where(line.warehouse.isin(warehouses))
		.groupby(line.item_code)
	).as_("shop_held")


# //// Neoffice — added: ERPNext 15 keeps the default warehouse in Stock Settings, ERPNext 16 on the Company, and a read of
# //// the old place on 16 is refused aloud. To reduce to the Company's once no site runs 15.
def get_stock_default_warehouse(company: str | None = None) -> str | None:
	"""The warehouse ERPNext takes when nobody names one; for a `company`, only one of its own."""
	if frappe.get_meta("Stock Settings").has_field("default_warehouse"):
		warehouse = frappe.db.get_single_value("Stock Settings", "default_warehouse")
		if company and warehouse and frappe.get_cached_value("Warehouse", warehouse, "company") != company:
			return None
		return warehouse
	company = (
		company
		or frappe.defaults.get_user_default("company")
		or frappe.defaults.get_global_default("company")
	)
	if not company or not frappe.get_meta("Company").has_field("default_warehouse"):
		return None
	return frappe.get_cached_value("Company", company, "default_warehouse")


def get_receiving_warehouse() -> str | None:
	"""Where stock for the store is booked: its warehouse, or one under it when it is a group."""
	shop = frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")
	if not shop or not frappe.db.get_value("Warehouse", shop, "is_group"):
		return shop or None
	leaves = frappe.get_all(
		"Warehouse",
		filters={"name": ["in", get_leaf_warehouses(shop)], "disabled": 0},
		pluck="name",
		order_by="lft asc",
	)
	preferred = (
		frappe.defaults.get_user_default("default_warehouse"),
		get_stock_default_warehouse(),
	)
	return next((name for name in preferred if name in leaves), leaves[0] if leaves else None)


def get_sales_unit_factors(item_codes) -> dict[str, float]:
	"""Stock units in one sales unit, for the items sold in a unit other than their stock unit. Read for all at once;
	Commera's own reading answers for those without a conversion of their own: their template's, or the site's."""
	from commera.catalog import stock  # which imports this module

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
	return factors | stock.get_sales_unit_factors([code for code in item_codes if code not in factors])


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

	if not batches:
		return {}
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
	# condition.py imports commera.catalog.grid, which imports this module.
	from commera.webshop_catalog.condition import get_conditions

	if sells_everything_out_of_stock():
		# A used unit is one of a kind: there is no other to order. Only its own box says otherwise.
		return set(item_codes) - set(get_conditions(item_codes)) | get_flagged_for_backorder(item_codes)
	return get_flagged_for_backorder(item_codes)


def sells_everything_out_of_stock() -> bool:
	"""The shop's own setting: whatever a product says, an empty shelf stops no sale but a used unit's."""
	return has_field("Commera Settings", "custom_allow_items_not_in_stock") and bool(
		cint(frappe.db.get_single_value("Commera Settings", "custom_allow_items_not_in_stock"))
	)


def get_flagged_for_backorder(item_codes) -> set[str]:
	# commera.catalog.grid, which it imports, imports this module.
	from commera.webshop_catalog import shop_sheet

	return shop_sheet.get_ticked(item_codes, shop_sheet.BACKORDER)


def has_field(doctype: str, fieldname: str) -> bool:
	return bool(frappe.get_meta(doctype).has_field(fieldname))


@contextmanager
def as_administrator():
	"""ERPNext's batch quantities check `select` on Batch, which a shopper does not hold. `frappe.set_user` also
	empties the request's form and session data: they come back with the user."""
	user, sid, data, form = (
		frappe.session.user,
		frappe.session.sid,
		frappe.session.data,
		frappe.local.form_dict,
	)
	frappe.set_user("Administrator")  # nosemgrep: security.frappe-setuser
	try:
		yield
	finally:
		frappe.set_user(user)  # nosemgrep: security.frappe-setuser
		frappe.session.sid, frappe.session.data, frappe.local.form_dict = sid, data, form
