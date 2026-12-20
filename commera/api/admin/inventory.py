# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe import _
from frappe.query_builder import Case, Order

# //// Neoffice — Sum: what is on order at the supplier.
from frappe.query_builder.functions import Coalesce, Count, Lower, NullIf, Sum
from frappe.utils import create_batch
from frappe.utils.data import cint, cstr, flt

from commera import stock_receipt  # //// Neoffice — see book_stock_receipts
from commera.core import retry_on_deadlock, run_once_per_request_key, stock_receipt_payload
from commera.utils import IN_CLAUSE_CHUNK_SIZE, get_first_option_photos
from commera.webshop_catalog import sources  # //// Neoffice — the store and supplier stocks
from commera.webshop_catalog.stock import (  # //// Neoffice — the store's warehouses
	get_receiving_warehouse,
	get_shop_bins,
	get_store_warehouses,
)

PAGE_LENGTH = 50
LOW_STOCK_THRESHOLD = 5


@frappe.whitelist()
@frappe.read_only()
def get_inventory(
	availability: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	include_images: bool = True,
	sort: bool = True,
):
	"""Every sellable size and what is left of it."""
	frappe.has_permission("Item", ptype="read", throw=True)

	# //// Neoffice — the store's warehouses (a group counts them all), summed per item before the join.
	warehouses = get_store_warehouses(get_ecommerce_warehouse())
	csi = frappe.qb.DocType("Color Size Item")
	sav = frappe.qb.DocType("Style Attribute Variant")
	tpl = frappe.qb.DocType("Item").as_("tpl_item")
	var_item = frappe.qb.DocType("Item").as_("var_item")
	bin_dt = get_shop_bins(warehouses or [""])  # //// Neoffice
	needs_var_item = sort or availability in ("low", "restock")  # //// Neoffice — restock reads the level

	product_expr = Coalesce(NullIf(tpl.item_name, ""), sav.item_style)
	low_level_expr = (
		Case().when(Coalesce(var_item.safety_stock, 0) > 0, var_item.safety_stock).else_(LOW_STOCK_THRESHOLD)
		if needs_var_item
		else frappe.qb.terms.ValueWrapper(LOW_STOCK_THRESHOLD)
	)
	# //// Neoffice — the store's warehouses, a group included.
	stock_expr = Coalesce(bin_dt.actual_qty, 0) if warehouses else frappe.qb.terms.ValueWrapper(0)
	committed_expr = Coalesce(bin_dt.reserved_qty, 0) if warehouses else frappe.qb.terms.ValueWrapper(0)

	def build_base():
		q = (
			frappe.qb.from_(csi)
			.join(sav)
			.on(sav.name == csi.parent)
			.left_join(tpl)
			.on(tpl.name == sav.item_style)
			.where((csi.parenttype == "Style Attribute Variant") & (Coalesce(csi.item_code, "") != ""))
		)
		if needs_var_item:
			q = q.left_join(var_item).on(var_item.name == csi.item_code)
		if warehouses:
			q = q.left_join(bin_dt).on(bin_dt.item_code == csi.item_code)  # //// Neoffice
		if availability == "out":
			q = q.where(stock_expr <= 0)
		elif availability == "low":
			q = q.where((stock_expr > 0) & (stock_expr <= low_level_expr))
		elif availability == "restock":
			# //// Neoffice — what to restock: every size at or under its level, empty or not.
			# Nora reads this list as it is: the gap is counted here, by the shop, never by her.
			q = q.where(stock_expr <= low_level_expr)
		if search:
			needle = f"%{cstr(search).casefold()}%"
			q = q.where(Lower(product_expr).like(needle) | Lower(csi.item_code).like(needle))
		return q

	start = cint(start)
	page_length = cint(page_length) or PAGE_LENGTH

	page_query = build_base().select(
		csi.item_code,
		product_expr.as_("product"),
		sav.item_style.as_("product_name"),
		Coalesce(NullIf(sav.attribute_value, ""), sav.display_name).as_("option"),
		sav.name.as_("variant"),
		csi.size,
		stock_expr.as_("stock"),
		committed_expr.as_("committed"),
		sav.is_published,
		low_level_expr.as_("low_stock_level"),
	)
	if sort:
		# //// Neoffice — with no store warehouse the stock is the constant 0, and ORDER BY 0 is an SQL error.
		if availability == "restock":
			# //// Neoffice — the biggest gap first (the level minus the stock), then by name.
			page_query = page_query.orderby(low_level_expr - stock_expr, order=Order.desc)
		elif warehouses:
			page_query = page_query.orderby(stock_expr, order=Order.asc)
		page_query = page_query.orderby(product_expr, order=Order.asc)
	page_rows = page_query.limit(page_length).offset(start).run(as_dict=True)

	if start == 0 and len(page_rows) < page_length:
		total = len(page_rows)
	else:
		total = cint(build_base().select(Count("*")).run()[0][0])

	if not page_rows:
		return {"rows": [], "total": total, "low_stock_threshold": LOW_STOCK_THRESHOLD}

	# Only fetch first option photos for variants on this page (skipped for analytics reports).
	first_image_by_variant = (
		get_first_option_photos([row.variant for row in page_rows]) if include_images else {}
	)

	rows = []
	for row in page_rows:
		quantity = flt(row.stock)
		low_level = cint(row.low_stock_level) or LOW_STOCK_THRESHOLD
		rows.append(
			{
				"item_code": row.item_code,
				"product": row.product or row.product_name,
				"product_name": row.product_name,
				"option": row.option,
				"variant": row.variant,
				"size": row.size,
				"image": first_image_by_variant.get(row.variant),
				"stock": quantity,
				"committed": flt(row.committed),
				"is_published": bool(row.is_published),
				"low_stock_level": low_level,
				"to_restock": max(low_level - quantity, 0),  # //// Neoffice — the gap to the level
				"availability": describe_availability(quantity, low_level),
			}
		)

	return {
		"rows": rows,
		"total": total,
		"low_stock_threshold": LOW_STOCK_THRESHOLD,
		"several_stocks": add_source_columns(rows),  # //// Neoffice
	}


def add_source_columns(rows: list[dict]) -> bool:
	"""//// Neoffice — beside the store's stock: the supplier's, what was ordered from it, what can be sold."""
	if not sources.get_engine():
		return False
	held = read_held_for_other_lines([row["item_code"] for row in rows])
	bin_dt = frappe.qb.DocType("Bin")
	ordered = dict(
		frappe.qb.from_(bin_dt)
		.select(bin_dt.item_code, Sum(bin_dt.ordered_qty))
		.where(bin_dt.item_code.isin([row["item_code"] for row in rows]))
		.groupby(bin_dt.item_code)
		.run()
	)
	for row in rows:
		row.update(
			sources.get_stock_columns(cstr(row["item_code"])), on_order=flt(ordered.get(row["item_code"]))
		)
		# //// Neoffice — goods held for another stock's line are not available to anyone else.
		if reserved := held.get(row["item_code"]):
			row["committed"] = flt(row.get("committed")) + flt(reserved)
	return True


def read_held_for_other_lines(item_codes: list[str]) -> dict[str, float]:
	"""//// Neoffice — what the store holds for order lines of another stock (received from a supplier):
	Bin.reserved_qty counts those where the line is written, not where the goods are."""
	sre = frappe.qb.DocType("Stock Reservation Entry")
	line = frappe.qb.DocType("Sales Order Item")
	# //// Neoffice — the store's warehouses, a group included.
	warehouses = get_store_warehouses(get_ecommerce_warehouse()) or [""]
	return dict(
		frappe.qb.from_(sre)
		.inner_join(line)
		.on(line.name == sre.voucher_detail_no)
		.select(sre.item_code, Sum(sre.reserved_qty - sre.delivered_qty))
		.where(
			(sre.docstatus == 1)
			& (sre.voucher_type == "Sales Order")
			& sre.status.notin(["Delivered", "Cancelled"])
			& sre.warehouse.isin(warehouses)  # //// Neoffice
			& line.warehouse.notin(warehouses)
			& sre.item_code.isin(item_codes)
		)
		.groupby(sre.item_code)
		.run()
	)


def get_low_stock_levels(item_codes) -> dict:
	"""The level each size is judged low at: Item.safety_stock where catalog.set_restock_level set one, the
	store default otherwise. Chunked - every sellable size in the store goes into this IN (...)."""
	if not item_codes:
		return {}

	levels = {}
	for item_code_chunk in create_batch(list(item_codes), IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			"Item", filters={"name": ["in", item_code_chunk]}, fields=["name", "safety_stock"]
		):
			levels[cstr(row.name)] = cint(row.safety_stock) or LOW_STOCK_THRESHOLD
	return levels


def describe_availability(quantity, low_level: int = LOW_STOCK_THRESHOLD):
	if quantity <= 0:
		return "Out of stock"
	if quantity <= low_level:
		return "Low"
	return "In stock"


def get_ecommerce_warehouse():
	return frappe.get_cached_value("Commera Settings", "Commera Settings", "ecommerce_warehouse")


@frappe.whitelist(methods=["POST"])
def receive_stock(
	received_quantities: dict | str,
	valuation_rates: dict | str | None = None,
	request_key: str | None = None,
	supplier: str | None = None,  # //// Neoffice — from a supplier it is a Purchase Receipt
):
	"""Take stock in across any mix of products in one receipt. A rate is optional per line: Style Attribute
	Variant.receive_stock() falls back to the item's own valuation where none is given."""
	return run_once_per_request_key(
		"inventory.receive_stock",
		request_key,
		# //// Neoffice — the supplier is part of what a request key stands for (as in Style Attribute Variant)
		[*stock_receipt_payload(received_quantities, valuation_rates), cstr(supplier).strip()],
		lambda: book_stock_receipts(received_quantities, valuation_rates, supplier),
	)


# //// Neoffice — takes stock in: one Purchase Receipt from a supplier, else a Stock Entry. A cost not typed
# //// comes from the ERP, and one is required (stock_receipt.py). Upstream's version has no supplier.
def book_stock_receipts(
	received_quantities: dict | str, valuation_rates: dict | str | None, supplier: str | None = None
) -> dict:
	received_quantities = frappe.parse_json(received_quantities)
	if not isinstance(received_quantities, dict):
		frappe.throw(_("received_quantities must map item codes to quantities"))

	valuation_rates = frappe.parse_json(valuation_rates) if valuation_rates else {}
	if not isinstance(valuation_rates, dict):
		frappe.throw(_("valuation_rates must map item codes to rates"))

	wanted = {
		cstr(code): flt(quantity) for code, quantity in received_quantities.items() if flt(quantity) > 0
	}
	if not wanted:
		frappe.throw(_("Enter a quantity for at least one item"))

	rows = frappe.get_all(
		"Color Size Item",
		filters={"item_code": ["in", list(wanted)], "parenttype": "Style Attribute Variant"},
		fields=["item_code", "parent"],
	)
	quantities_by_variant = {}
	rates_by_variant = {}
	for row in rows:
		item_code = cstr(row.item_code)
		quantities_by_variant.setdefault(row.parent, {})[item_code] = wanted[item_code]
		# A rate whose line carries no quantity is dropped along with it, so it can never
		# reach receive_stock() as a size the receipt does not hold.
		if item_code in valuation_rates:
			rates_by_variant.setdefault(row.parent, {})[item_code] = valuation_rates[item_code]

	unknown = sorted(set(wanted) - {cstr(row.item_code) for row in rows})
	if unknown:
		frappe.throw(_("Not a sellable size: {0}").format(", ".join(unknown)))

	# //// Neoffice — one delivery from a supplier is one document, whatever the pages it spans.
	if cstr(supplier).strip():
		warehouse = get_receiving_warehouse()  # //// Neoffice — a warehouse stock can be booked in
		if not warehouse:
			frappe.throw(_("Set Ecommerce Warehouse in Commera Settings before receiving stock"))
		return {"purchase_receipt": stock_receipt.receive(wanted, valuation_rates, warehouse, supplier)}

	stock_entries = []
	for variant_name, quantities in quantities_by_variant.items():
		variant = frappe.get_doc("Style Attribute Variant", variant_name)
		stock_entries.append(variant.receive_stock(quantities, rates_by_variant.get(variant_name)))

	return {"stock_entries": stock_entries}


@frappe.whitelist()
@frappe.read_only()
def get_receive_costs(item_codes: list | str, supplier: str | None = None) -> dict:
	"""//// Neoffice — added: what each item costs, for the Add stock window to start from."""
	frappe.has_permission("Stock Entry", ptype="create", throw=True)
	item_codes = [cstr(code) for code in frappe.parse_json(item_codes)]
	warehouse = get_receiving_warehouse()
	if not item_codes:
		return {}
	return stock_receipt.get_costs(item_codes, warehouse, from_supplier=bool(cstr(supplier).strip()))


@frappe.whitelist()
@frappe.read_only()
def search_suppliers(search: str | None = None) -> list:
	"""//// Neoffice — added: the ERP's suppliers, for a delivery received in the store."""
	needle = f"%{cstr(search).strip()}%"
	return frappe.get_list(
		"Supplier",
		filters={"disabled": 0},
		or_filters={"name": ["like", needle], "supplier_name": ["like", needle]},
		fields=["name as value", "supplier_name as label"],
		order_by="supplier_name asc",
		limit=20,
	)


@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def set_stock(counts: list | str):
	frappe.has_permission("Stock Entry", ptype="create", throw=True)
	counts = frappe.parse_json(counts)
	if not isinstance(counts, list) or not counts:
		frappe.throw(_("counts must list item_code, quantity and expected_quantity"))

	# //// Neoffice — the store's stock is the total of its warehouses (a group counts them all, as the list shows
	# //// it); a change is booked in the one warehouse stock is received into (upstream reads and books one).
	store_warehouses = get_store_warehouses(get_ecommerce_warehouse())
	warehouse = get_receiving_warehouse()
	if not store_warehouses or not warehouse:
		frappe.throw(_("Set Ecommerce Warehouse in Commera Settings before changing stock"))

	wanted = {cstr(count["item_code"]): count for count in counts}
	sizes = dict(
		frappe.get_all(
			"Color Size Item",
			filters={"item_code": ["in", list(wanted)], "parenttype": "Style Attribute Variant"},
			fields=["item_code", "size"],
			as_list=True,
		)
	)
	unknown = sorted(set(wanted) - set(sizes))
	if unknown:
		frappe.throw(_("Not a sellable size: {0}").format(", ".join(unknown)))

	changes = {}
	for item_code in sorted(wanted):
		quantity = flt(wanted[item_code]["quantity"])
		if quantity < 0:
			frappe.throw(_("Stock cannot be negative."))
		stock_uom = frappe.get_cached_value("Item", item_code, "stock_uom")
		if quantity % 1 and frappe.get_cached_value("UOM", stock_uom, "must_be_whole_number"):
			frappe.throw(_("Enter a whole number."))

		bin_name = get_or_make_bin(item_code, warehouse)
		# //// Neoffice — the booked bin is locked, the quantity compared is the store's total (see above)
		frappe.db.get_value("Bin", bin_name, "actual_qty", for_update=True)
		current_quantity = get_store_quantity(item_code, store_warehouses)
		if quantity == current_quantity:
			continue
		if flt(wanted[item_code]["expected_quantity"]) != current_quantity:
			shown = int(current_quantity) if current_quantity.is_integer() else current_quantity
			if len(wanted) > 1:
				frappe.throw(
					_(
						"Stock of {0} changed to {1} while you were editing. Check the numbers and save again."
					).format(sizes[item_code], shown)
				)
			frappe.throw(
				_("Stock changed to {0} while you were editing. Check the number and save again.").format(
					shown
				)
			)
		changes[item_code] = quantity - current_quantity

	receipts = {item_code: change for item_code, change in changes.items() if change > 0}
	if receipts:
		book_stock_receipts(receipts, None)
	for item_code, change in changes.items():
		if change < 0:
			book_stock_removal(item_code, -change, warehouse)
	return {"stock": {item_code: flt(count["quantity"]) for item_code, count in wanted.items()}}


def book_stock_removal(item_code: str, quantity: float, warehouse: str):
	stock_entry = frappe.new_doc("Stock Entry")
	stock_entry.stock_entry_type = "Material Issue"
	stock_entry.company = frappe.get_cached_value("Warehouse", warehouse, "company")
	stock_entry.append("items", {"item_code": item_code, "qty": quantity, "s_warehouse": warehouse})
	stock_entry.insert()
	stock_entry.submit()


def get_store_quantity(item_code: str, warehouses: list[str]) -> float:
	"""//// Neoffice — what the store holds of one item: its stock summed over its warehouses."""
	bin_dt = frappe.qb.DocType("Bin")
	return flt(
		frappe.qb.from_(bin_dt)
		.select(Sum(bin_dt.actual_qty))
		.where((bin_dt.item_code == item_code) & bin_dt.warehouse.isin(warehouses))
		.run()[0][0]
	)


# commera keeps no adjustment-with-reason ledger of its own, so get_stock_movements() below reads
# ERPNext's Stock Ledger Entry, scoped to the shop's own warehouse.
STOCK_ENTRY_REASON_LABELS = {
	"Material Receipt": "Received",
	"Material Issue": "Removed",
	"Material Transfer": "Transferred",
}
VOUCHER_TYPE_REASON_LABELS = {
	"Delivery Note": "Sold",
	"Sales Invoice": "Sold",
	"Stock Reconciliation": "Stock count",
	"Purchase Receipt": "Received",
}


@frappe.whitelist()
@frappe.read_only()
def get_stock_movements(start: int = 0, page_length: int = PAGE_LENGTH):
	"""Every stock movement against the shop's own warehouse, newest first. Read-only."""
	# Gated the same way get_inventory() is, on Item read - Stock Ledger Entry's own permission
	# is narrower than the role the dashboard runs under actually needs for this read.
	frappe.has_permission("Item", ptype="read", throw=True)

	warehouses = get_store_warehouses(get_ecommerce_warehouse())  # //// Neoffice — see get_inventory
	if not warehouses:
		return {"rows": [], "total": 0}

	filters = {"warehouse": ["in", warehouses], "is_cancelled": 0}  # //// Neoffice
	total = frappe.db.count("Stock Ledger Entry", filters)

	entries = frappe.get_all(
		"Stock Ledger Entry",
		filters=filters,
		fields=[
			"name",
			"posting_date",
			"posting_time",
			"item_code",
			"actual_qty",
			"voucher_type",
			"voucher_no",
			"owner",
		],
		order_by="posting_date desc, posting_time desc, creation desc",
		start=cint(start),
		page_length=cint(page_length) or PAGE_LENGTH,
	)
	if not entries:
		return {"rows": [], "total": total}

	item_codes = list({cstr(row.item_code) for row in entries})
	product_by_item_code = get_product_titles(item_codes)
	reason_by_voucher = get_movement_reasons(entries)
	full_name_by_user = get_user_full_names([row.owner for row in entries])

	rows = []
	for row in entries:
		item_code = cstr(row.item_code)
		rows.append(
			{
				"name": row.name,
				"date": row.posting_date,
				"sku": item_code,
				"product": product_by_item_code.get(item_code, item_code),
				"delta": flt(row.actual_qty),
				"reason": reason_by_voucher.get((row.voucher_type, row.voucher_no), row.voucher_type),
				"by": full_name_by_user.get(row.owner, row.owner),
			}
		)

	return {"rows": rows, "total": total}


def get_product_titles(item_codes):
	"""The parent product's title for a set of sizes - one batched hop through Color Size Item
	and Style Attribute Variant to Item.item_name, same join shape get_inventory() uses."""
	sizes = frappe.get_all(
		"Color Size Item",
		filters={"item_code": ["in", item_codes], "parenttype": "Style Attribute Variant"},
		fields=["item_code", "parent"],
	)
	if not sizes:
		return {}

	variants = frappe.get_all(
		"Style Attribute Variant",
		filters={"name": ["in", list({row.parent for row in sizes})]},
		fields=["name", "item_style"],
	)
	item_style_by_variant = {row.name: row.item_style for row in variants}

	item_styles = list({item_style for item_style in item_style_by_variant.values() if item_style})
	titles = (
		{
			row.name: row.item_name
			for row in frappe.get_all(
				"Item", filters={"name": ["in", item_styles]}, fields=["name", "item_name"]
			)
		}
		if item_styles
		else {}
	)

	product_by_item_code = {}
	for row in sizes:
		item_style = item_style_by_variant.get(row.parent)
		product_by_item_code[cstr(row.item_code)] = titles.get(item_style) or item_style
	return product_by_item_code


def get_movement_reasons(entries):
	"""A human reason per (voucher_type, voucher_no) - only Stock Entry needs a second lookup,
	to tell a receipt from an issue; every other voucher type reads off VOUCHER_TYPE_REASON_LABELS."""
	stock_entry_names = list({row.voucher_no for row in entries if row.voucher_type == "Stock Entry"})
	stock_entry_type_by_name = (
		{
			row.name: row.stock_entry_type
			for row in frappe.get_all(
				"Stock Entry",
				filters={"name": ["in", stock_entry_names]},
				fields=["name", "stock_entry_type"],
			)
		}
		if stock_entry_names
		else {}
	)

	reasons = {}
	for row in entries:
		key = (row.voucher_type, row.voucher_no)
		if row.voucher_type == "Stock Entry":
			stock_entry_type = stock_entry_type_by_name.get(row.voucher_no)
			reasons[key] = STOCK_ENTRY_REASON_LABELS.get(
				stock_entry_type, stock_entry_type or row.voucher_type
			)
		else:
			reasons[key] = VOUCHER_TYPE_REASON_LABELS.get(row.voucher_type, row.voucher_type)
	return reasons


def get_user_full_names(owners):
	names = list({owner for owner in owners if owner})
	if not names:
		return {}
	return {
		row.name: row.full_name
		for row in frappe.get_all("User", filters={"name": ["in", names]}, fields=["name", "full_name"])
	}
