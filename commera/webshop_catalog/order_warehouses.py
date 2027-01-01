# //// Neoffice — added file (no upstream equivalent)
"""A shop may sell from a group of warehouses: it counts what the whole group holds, and each line of its orders names a warehouse of
it. ERPNext refuses a group there, and the order of a card payment is only made once the card is charged."""

from collections import defaultdict

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt

from commera import neo_utils
from commera.checkout.prices import describe_items
from commera.checkout.refusals import refuse_payment
from commera.sdk import STORE_ORDER_TYPE
from commera.webshop_catalog import sources
from commera.webshop_catalog.stock import (
	count_free_units,
	get_bundle_parts,
	get_leaf_warehouses,
	get_stock_default_warehouse,
)

PICKUP_FIELDS = ("custom_is_store_pickup", "custom_store")
PART_FIELDS = ("item_code", "parent_detail_docname", "warehouse")
LINE_FIELDS = ("item_code", "item_name", "qty", "conversion_factor", "warehouse")


def leave_the_group(order, method=None):
	"""Sales Order before_insert, once a pickup had its turn (orders/neo_pickup.py): a line sold from a group leaves from the first
	warehouse of it that holds enough, else from the first in use. A group with none in use stays, for ERPNext to refuse."""
	if order.order_type != STORE_ORDER_TYPE:
		return
	# The parts of a bundle come along with the warehouse the cart gave them: without it ERPNext places them with their line,
	# but for the order that amends another (Frappe 15), which it refuses as it stands.
	for part in () if order.get("amended_from") else order.get("packed_items") or ():
		if is_group(part.warehouse):
			part.warehouse = None
	in_use = {
		name: get_warehouses_in_use(name, order.company)
		for name in {row.warehouse for row in order.items}
		if is_group(name)
	}
	if not in_use:
		return
	units = read_units(order.items)
	free = read_free_units(units, in_use)
	# What a line already takes from a warehouse is not there for the line of a group.
	for row, needed in zip(order.items, units, strict=True):
		if row.warehouse not in in_use:
			take(free, row.warehouse, needed)
	for row, needed in zip(order.items, units, strict=True):
		if names := in_use.get(row.warehouse):
			row.warehouse = choose(free, names, needed)
			take(free, row.warehouse, needed)


def read_units(rows) -> list[dict[str, float]]:
	"""Per line, {item: stock units} it takes off the shelf: a bundle its parts, an item kept out of stock nothing."""
	bundles = get_bundle_parts([row.item_code for row in rows])
	units = []
	for row in rows:
		needed = defaultdict(float)
		for item_code, in_one in bundles.get(row.item_code) or [(cstr(row.item_code), 1)]:
			if frappe.get_cached_value("Item", item_code, "is_stock_item"):
				needed[item_code] += in_one * flt(row.qty) * (flt(row.conversion_factor) or 1)
		units.append(needed)
	return units


def read_free_units(units: list[dict], in_use: dict[str, list]) -> dict[tuple, float]:
	"""{(item, warehouse): stock units free}, counted as the shop counts them."""
	codes, free = list({code for needed in units for code in needed}), defaultdict(float)
	for name in {name for names in in_use.values() for name in names} if codes else ():
		counted = count_free_units(codes, name, neo_utils.get_warehouse_stocks(codes, name))
		free.update({(code, name): qty for code, qty in counted.items()})
	return free


def take(free: dict, warehouse: str | None, needed: dict[str, float]):
	for item_code, qty in needed.items():
		free[item_code, warehouse] -= qty


def choose(free: dict, names: list[str], needed: dict[str, float]) -> str:
	covers = (
		name for name in names if all(flt(free[code, name] - qty, 6) >= 0 for code, qty in needed.items())
	)
	return next(covers, names[0])


def is_group(warehouse: str | None) -> bool:
	return bool(warehouse and cint(frappe.get_cached_value("Warehouse", warehouse, "is_group")))


def get_warehouses_in_use(group: str, company: str) -> list[str]:
	"""The warehouses of a group an order can name, in the order of the tree: one that is a stock of its own comes last."""
	filters = {"name": ["in", get_leaf_warehouses(group)], "disabled": 0, "company": company}
	names = frappe.get_all("Warehouse", filters, pluck="name", order_by="lft asc")
	engine = sources.get_engine()
	return sorted(names, key=lambda name: bool(engine and engine.get_source_for_warehouse(name)))


def name_a_warehouse(warehouse: str | None, company: str) -> str | None:
	"""One a document of the ERP can name: itself, or the first in use of the group."""
	names = get_warehouses_in_use(warehouse, company) if is_group(warehouse) else []
	return names[0] if names else warehouse


def get_erp_warehouses(item_code: str, company: str) -> list[str]:
	"""Where ERPNext takes an item from when nobody names a warehouse (get_item_details.get_item_warehouse)."""
	from erpnext.setup.doctype.brand.brand import get_brand_defaults
	from erpnext.setup.doctype.item_group.item_group import get_item_group_defaults
	from erpnext.stock.doctype.item.item import get_item_defaults

	readers = (get_item_defaults, get_item_group_defaults, get_brand_defaults)
	named = [(read(item_code, company) or {}).get("default_warehouse") for read in readers]
	return [name for name in (*named, get_stock_default_warehouse(company)) if name]


def refuse_what_the_erp_would(quotation) -> None:
	"""Before the money is taken: what ERPNext would refuse of the warehouses of the order, asked of ERPNext itself."""
	order = frappe.new_doc("Sales Order")
	order.update({"company": quotation.company, "order_type": STORE_ORDER_TYPE})
	order.update({fieldname: quotation.get(fieldname) for fieldname in PICKUP_FIELDS})
	for row in quotation.items:
		if not row.get("is_alternative"):  # ERPNext leaves it out of the order
			line = {fieldname: row.get(fieldname) for fieldname in LINE_FIELDS}
			order.append("items", {**line, "quotation_item": row.name})
	for part in quotation.get("packed_items") or ():
		order.append("packed_items", {fieldname: part.get(fieldname) for fieldname in PART_FIELDS})
	refused = read_refusals(order)
	if refused:
		message = _("{0} cannot be ordered right now. Please contact the store.")
		refuse_payment(message.format(describe_items(set(refused))), quotation.name, reasons=refused)


def read_refusals(order) -> dict[str, str]:
	"""{item: what ERPNext says of the warehouse of its line, or of a part of it}."""
	from commera.orders.neo_pickup import hold_goods_at_the_place

	for row in order.items:
		# As ERPNext makes the order, before its hooks: a line that names no warehouse takes the one of its defaults.
		row.warehouse = row.warehouse or next(iter(get_erp_warehouses(row.item_code, order.company)), None)
	hold_goods_at_the_place(order)
	leave_the_group(order)
	refused, lines = {}, order.items
	placed = defaultdict(dict)  # by the cart: a part that has left the bundle since still comes along
	for part in order.packed_items:
		if part.warehouse:
			placed[part.parent_detail_docname][part.item_code] = part.warehouse
	bundles = get_bundle_parts([row.item_code for row in lines])
	for row in lines:
		order.items = [row]
		packed = (
			pack(bundles.get(row.item_code, ()), row.warehouse, order.company) | placed[row.quotation_item]
		)
		order.set("packed_items", [{"item_code": code, "warehouse": name} for code, name in packed.items()])
		try:
			order.validate_warehouse()
		except frappe.ValidationError as refusal:
			frappe.clear_last_message()
			refused[row.item_code] = f"{row.warehouse}: {refusal}"
	return refused


def pack(parts, warehouse: str | None, company: str) -> dict[str, str | None]:
	"""{part of a bundle: its warehouse}, as ERPNext packs it (packed_item.update_packed_item_stock_data): the one of the line, but for a
	part kept out of stock whose item names its own."""
	from erpnext.stock.doctype.packed_item.packed_item import get_packed_item_details

	packed = {}
	for item_code, _qty in parts:
		part = get_packed_item_details(item_code, company)
		has_its_own = part.default_warehouse and not (part.is_stock_item and warehouse)
		packed[item_code] = part.default_warehouse if has_its_own else warehouse
	return packed


def get_sold_from(lines, get_source) -> dict[str, str]:
	"""{order line: the stock it was sold from}, when the shop sells from several: its warehouse, or the group it was taken out of, which
	the line of the cart still names. A warehouse that is a stock of its own speaks for itself."""
	sold = {line.name: line.warehouse for line in lines}
	asked = {
		line.name: line.get("quotation_item")
		for line in lines
		if line.get("quotation_item") and not get_source(line.warehouse)
	}
	if not asked:
		return sold
	filters = {"name": ["in", list(set(asked.values()))]}
	carts = dict(frappe.get_all("Quotation Item", filters, ["name", "warehouse"], as_list=True))
	held = {group: get_leaf_warehouses(group) for group in set(carts.values()) if is_group(group)}
	for name, quotation_item in asked.items():
		group = carts.get(quotation_item)
		if sold[name] in held.get(group, ()):
			sold[name] = group
	return sold


def describe_shop() -> dict:
	"""For the merchant: where the shop counts its stock, the warehouses its orders can name, and the sales the ERP would refuse."""
	settings = frappe.get_cached_doc("Commera Settings")
	shop, company = settings.ecommerce_warehouse, settings.company
	in_use = get_warehouses_in_use(shop, company) if is_group(shop) else []
	problems = {name: read_problem(name, company) for name in get_selling_warehouses(shop)}
	return {
		"warehouse": shop or "",
		"label": get_label(shop) if shop else "",
		"is_group": int(is_group(shop)),
		"warehouses": [get_label(name) for name in in_use],
		"problems": [
			{"warehouse": name, "label": get_label(name), "problem": problem}
			for name, problem in problems.items()
			if problem
		],
	}


def get_label(warehouse: str) -> str:
	return frappe.get_cached_value("Warehouse", warehouse, "warehouse_name") or warehouse


def get_selling_warehouses(shop: str | None) -> list[str]:
	"""Every one goods can be sold from: the shop's, and with several stocks each of them and those the pages of the products name."""
	names = [shop]
	if sources.get_engine():
		names += [row.warehouse for row in frappe.get_cached_doc(sources.SETTINGS).warehouse_sources]
		page, item = frappe.qb.DocType("Website Item"), frappe.qb.DocType("Item")
		names += (
			frappe.qb.from_(page)
			.join(item)
			.on(item.name == page.item_code)
			.select(page.website_warehouse)
			.distinct()
			.where((page.published == 1) & (item.is_stock_item == 1))
			.where(page.warehouse_sources_mode.isnull() | (page.warehouse_sources_mode != "Off"))
		).run(pluck=True)
	return list(dict.fromkeys(filter(None, names)))


def read_problem(name: str, company: str) -> str:
	"""What makes the ERP refuse an order sold from this warehouse."""
	warehouse = frappe.db.get_value("Warehouse", name, ["is_group", "disabled", "company"], as_dict=True)
	if not warehouse:
		return ""
	if warehouse.company != company:
		return _("This warehouse belongs to another company. Choose one of the company that sells.")
	if warehouse.is_group and not get_warehouses_in_use(name, company):
		return _("This group has no warehouse in use. Switch one of its warehouses on in the ERP.")
	if warehouse.disabled and not warehouse.is_group:
		return _("This warehouse is switched off. Switch it on in the ERP, or choose another one.")
	return ""
