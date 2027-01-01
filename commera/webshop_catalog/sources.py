# //// Neoffice — added file (no upstream equivalent)
"""The one door Commera reads several stocks (store, supplier) through: the engine of `commera.multi_warehouse`.
A site without its settings type, or with the feature off, sells from the shop warehouse alone."""

import frappe
from frappe import _
from frappe.utils import cint, create_batch, cstr, flt, formatdate, getdate

from commera import doctype_owner
from commera.multi_warehouse import sources as engine_module  # //// Neoffice — see get_engine
from commera.webshop_catalog.trust import get_promised_delay

SETTINGS = "Webshop Settings"
IN_CLAUSE_CHUNK_SIZE = 1000


def get_engine():
	"""The engine's source module when this site sells from several sources, else None."""
	# //// Neoffice — the engine lives in Commera since 2026-12-23, where this read the module of webshop and
	# //// stopped at "webshop is not installed". What it still needs is the type that holds its switches and its
	# //// sources: loadable while webshop owns it, and after the exchange (note 153, pas 4) without webshop.
	if not has_engine_settings():
		return None
	return engine_module if engine_module.is_enabled() else None


def has_engine_settings() -> bool:
	"""Whether `Webshop Settings` loads on this site; asked once per request, it does not change within one."""
	flags = frappe.local.flags
	if "commera_engine_settings" not in flags:
		flags["commera_engine_settings"] = doctype_owner.is_doctype_loadable(SETTINGS)
	return flags["commera_engine_settings"]


def get_items_with_sources(item_codes) -> set[str]:
	"""The items among `item_codes` the engine may list sources for, read for all at once (a superset of its
	non-empty answers: own or template warehouse, custom list, supplier stock); the engine decides for these."""
	codes = {cstr(code) for code in item_codes}
	engine = get_engine()
	if not engine or not (hasattr(engine, "get_source_rows") and hasattr(engine, "get_settings")):
		return codes if engine else set()
	rows = engine.get_source_rows(engine.get_settings())
	automatic = [row for row in rows if cint(row.get("auto_enable_if_stock"))]
	if any(row.get("stock_basis") == "Item Field" for row in automatic):
		return codes  # a field read on each item says nothing before it is read
	chains = get_template_chains(codes)
	website_items = get_website_items({code for chain in chains.values() for code in chain})
	custom_or_own = {
		code
		for code, chain in chains.items()
		if any(
			(website_items.get(name) or {}).get("has_warehouse")
			or (website_items.get(name) or {}).get("custom")
			for name in chain
		)
	}
	return custom_or_own | get_stocked_in(automatic, codes - custom_or_own)


def get_template_chains(codes: set[str]) -> dict[str, list[str]]:
	"""{item: [the item, its template, the template's template…]}, each name once."""
	parents, pending = {}, set(codes)
	while pending:
		found = {}
		for chunk in create_batch(sorted(pending), IN_CLAUSE_CHUNK_SIZE):
			found.update(
				frappe.get_all(
					"Item", filters={"name": ["in", chunk]}, fields=["name", "variant_of"], as_list=True
				)
			)
		parents.update(found)
		pending = {parent for parent in found.values() if parent and parent not in parents}
	chains = {}
	for code in codes:
		chain, name = [], code
		while name and name not in chain:
			chain.append(name)
			name = parents.get(name)
		chains[code] = chain
	return chains


def get_website_items(item_codes: set[str]) -> dict[str, dict]:
	"""{item: whether a Website Item of it names a warehouse, whether one lists custom warehouses}."""
	found = {}
	for chunk in create_batch(sorted(item_codes), IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			"Website Item",
			filters={"item_code": ["in", chunk]},
			fields=["item_code", "website_warehouse", "warehouse_sources_mode"],
		):
			entry = found.setdefault(row.item_code, {"has_warehouse": False, "custom": False})
			entry["has_warehouse"] = entry["has_warehouse"] or bool(row.website_warehouse)
			entry["custom"] = entry["custom"] or row.warehouse_sources_mode == "Custom"
	return found


def get_stocked_in(automatic_rows: list, item_codes: set[str]) -> set[str]:
	"""The items with a positive quantity in the warehouse (or under the group) of an automatic source."""
	if not automatic_rows or not item_codes:
		return set()
	from erpnext.stock.doctype.warehouse.warehouse import get_child_warehouses

	warehouses = set()
	for row in automatic_rows:
		warehouses.add(row.warehouse)
		if frappe.get_cached_value("Warehouse", row.warehouse, "is_group"):
			warehouses.update(get_child_warehouses(row.warehouse))
	stocked = set()
	for chunk in create_batch(sorted(item_codes), IN_CLAUSE_CHUNK_SIZE):
		stocked.update(
			frappe.get_all(
				"Bin",
				filters={
					"item_code": ["in", chunk],
					"warehouse": ["in", sorted(warehouses)],
					"actual_qty": [">", 0],
				},
				pluck="item_code",
			)
		)
	return stocked


def get_shop_warehouse() -> str | None:
	return frappe.get_cached_value("Commera Settings", "Commera Settings", "ecommerce_warehouse")


def get_item_sources(item_code: str) -> list[frappe._dict]:
	"""The sources the item is sold from, the store first; [] when the shop warehouse alone sells it."""
	engine = get_engine()
	if not engine:
		return []
	item_sources = engine.get_item_warehouse_sources(item_code)
	shop = get_shop_warehouse()
	# A product with no warehouse of its own is held by the shop's, as everywhere else in Commera.
	if item_sources and shop and not any(source.is_primary for source in item_sources):
		others = [source for source in item_sources if source.warehouse != shop]
		return [make_shop_source(engine, item_code, shop), *others]
	return item_sources


def make_shop_source(engine, item_code: str, warehouse: str) -> frappe._dict:
	row = engine.get_source_for_warehouse(warehouse)
	quantity = flt(engine.get_source_qty(item_code, row or frappe._dict(warehouse=warehouse)))
	return frappe._dict(
		warehouse=warehouse,
		label=engine.get_source_label(warehouse),
		is_primary=1,
		is_supplier_source=0,
		supplier=None,
		stock_qty=quantity,
		in_stock=int(quantity > 0),
		lead_days=engine.estimate_lead_days(row) if row else 0,
		estimated_delivery=str(engine.estimate_delivery_date(row)) if row else None,
	)


def choose_warehouse(item_code: str, qty: float, wanted: str | None = None, held=()) -> str | None:
	"""The source a line of the item is sold from: the one asked for, else one the cart already holds, else
	the first that covers `qty`. None when the item has no source."""
	item_sources = {source.warehouse: source for source in get_item_sources(item_code)}
	if not item_sources:
		return None
	if wanted:
		if wanted not in item_sources:
			frappe.throw(_("Invalid stock source for {0}").format(item_code))
		return wanted
	for warehouse in held:
		if warehouse in item_sources:
			return warehouse
	covering = (name for name, source in item_sources.items() if flt(source.stock_qty) >= flt(qty))
	return next(covering, next(iter(item_sources)))


def keep_if_listed(item_code: str, warehouse: str | None) -> str | None:
	"""`warehouse` while the item is still sold from it, so a line can be chosen again otherwise."""
	if warehouse and any(source.warehouse == warehouse for source in get_item_sources(item_code)):
		return warehouse
	return None


def get_line_quantity(item_code: str, warehouse: str | None, stock: dict) -> float:
	"""What a line's source can promise, or the product's stock when the item has no source."""
	item_sources = get_item_sources(item_code) if warehouse else []
	if not item_sources:
		return flt(stock.get("stock_qty"))
	return next((flt(s.stock_qty) for s in item_sources if s.warehouse == warehouse), 0.0)


def get_stock_columns(item_code: str) -> dict:
	"""For the inventory: what the supplier holds and what the shop can sell; {} for a one-stock product."""
	item_sources = get_item_sources(item_code)
	if not item_sources:
		return {}
	return {
		"at_supplier": sum(flt(s.stock_qty) for s in item_sources if s.get("is_supplier_source")),
		"sellable": sum(flt(s.stock_qty) for s in item_sources),
	}


def describe_source(warehouse: str | None) -> dict | None:
	"""What the shopper reads about the source of a line: its name and its delay."""
	engine = get_engine() if warehouse else None
	if not engine:
		return None
	row = engine.get_source_for_warehouse(warehouse)
	return {
		"warehouse": warehouse,
		"label": engine.get_source_label(warehouse),
		"delivery_days": engine.estimate_lead_days(row) if row else None,
		"estimated_delivery": str(engine.estimate_delivery_date(row)) if row else None,
		"from_supplier": bool(row and row.get("is_supplier_source")),
	}


def name_with_source(title: str, warehouse: str | None) -> str:
	described = describe_source(warehouse)
	return f"{title} ({described['label']})" if described else title


def get_delivery_note(days: int | None) -> str:
	if not days:
		return ""
	return _("Delivery in about 1 day") if days == 1 else _("Delivery in about {0} days").format(days)


def get_source_delay(described: dict) -> str:
	"""What the store holds leaves at the delay the product page promises, when the shop wrote one: the cart never says
	another. A supplier's stock has its own."""
	promised = "" if described["from_supplier"] else get_promised_delay()
	return promised or get_delivery_note(described["delivery_days"])


def get_stock_note(quantity: float | None) -> str:
	if quantity is None:
		return ""
	return _("{0} in stock").format(f"{quantity:g}") if quantity > 0 else _("Sold out")


def to_stock_source(described: dict, quantity: float | None) -> dict:
	"""`sdk.types.StockSource`, from what describe_source says of a source and what it holds."""
	return {
		"warehouse": described["warehouse"],
		"label": described["label"],
		"quantity_available": quantity,
		"available": quantity is None or quantity > 0,
		"delivery_days": described["delivery_days"],
		"delivery_note": get_source_delay(described),
		"stock_note": get_stock_note(quantity),
		"from_supplier": described["from_supplier"],
	}


def get_choices(item_code: str, unlimited: bool) -> list[dict]:
	"""What the product page offers to choose between; [] when the item comes from one stock only."""
	item_sources = get_item_sources(item_code)
	if len(item_sources) < 2:
		return []
	return [
		to_stock_source(describe_source(source.warehouse), None if unlimited else flt(source.stock_qty))
		for source in item_sources
	]


def get_line_note(warehouse: str | None) -> str | None:
	"""Under a cart line: the name of its source, then its delay."""
	described = describe_source(warehouse)
	if not described:
		return None
	return " · ".join(filter(None, [described["label"], get_source_delay(described)]))


def is_awaited(line) -> bool:
	"""An order line's date is worth saying until all of it left and that day is over. The ERP takes what came
	back off `delivered_qty`: it left all the same."""
	if not line.delivery_date:
		return False
	returned = flt(line.returned_qty)
	if flt(line.delivered_qty) + returned < flt(line.qty):
		return True
	return not returned and getdate(line.delivery_date) >= getdate()


def get_order_line_notes(line_names: list[str]) -> dict[str, str]:
	"""Under an ordered line: the name of its source, then the date written on the order while it is awaited: nobody waits for a
	cancelled order. Nothing under a line its buyer collects: what matters is the place where it waits, and nothing is delivered."""
	engine = get_engine() if line_names else None
	if not engine:
		return {}
	from commera.commera_loyalty.sales import get_card_items
	from commera.refunds import is_cancelled
	from commera.webshop_catalog.order_warehouses import get_sold_from

	notes, cards = {}, get_card_items()
	lines = frappe.get_all(
		"Sales Order Item",
		filters={"name": ["in", line_names]},
		fields=[
			"name",
			"parent",
			"item_code",
			"quotation_item",
			"warehouse",
			"delivery_date",
			"qty",
			"delivered_qty",
			"returned_qty",
		],
	)
	orders = frappe.get_all(
		"Sales Order",
		filters={"name": ["in", list({line.parent for line in lines})]},
		fields=["name", "docstatus", "custom_ecommerce_status", "custom_is_store_pickup"],
	)
	collected = {order.name for order in orders if cint(order.custom_is_store_pickup)}
	cancelled = {order.name for order in orders if is_cancelled(order)}
	sold_from = get_sold_from(lines, engine.get_source_for_warehouse)
	for line in lines:
		# A gift card comes by email: no place, no date.
		if line.parent in collected or line.item_code in cards:
			continue
		if engine.get_source_for_warehouse(sold_from[line.name]):
			is_expected = line.parent not in cancelled and is_awaited(line)
			expected = is_expected and _("Expected delivery: {0}").format(formatdate(line.delivery_date))
			label = engine.get_source_label(sold_from[line.name])
			notes[line.name] = " · ".join(filter(None, [label, expected]))
	return notes


def set_delivery_dates(sales_order):
	"""Each line of a Sales Order gets the date its source can deliver it; the order, the latest of them."""
	engine = get_engine()
	if not engine:
		return
	dates = []
	for line in sales_order.get("items"):
		row = engine.get_source_for_warehouse(line.warehouse)
		if row:
			line.delivery_date = engine.estimate_delivery_date(row)
			dates.append(line.delivery_date)
	if dates:
		sales_order.delivery_date = max(dates)
