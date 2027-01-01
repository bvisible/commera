# //// Neoffice — added file (no upstream equivalent). Core resolution of the
# //// multi-warehouse feature: which stock sources a Website Item exposes,
# //// where each quantity is read from (real Bin or a synced Item field), and
# //// which source a cart line should target. Everything is gated on
# //// Webshop Settings.enable_multi_warehouse so that the feature switched off
# //// leaves the historical single-warehouse behaviour untouched.
# //// Neoffice — taken over from webshop on 2026-12-23 (it was webshop/webshop/multi_warehouse/sources.py):
# //// one copy, here. The old module path is this same module (an alias, see webshop's multi_warehouse
# //// folder), so the hooks, desk method paths and imports that still name it land here.

import frappe
from frappe import _
from frappe.utils import cint, flt

from commera.multi_warehouse.delays import (
	estimate_delivery_date,
	estimate_lead_days,
)

MODE_AUTO = "Auto"
MODE_CUSTOM = "Custom"
MODE_OFF = "Off"


def get_settings():
	return frappe.get_cached_doc("Webshop Settings")


def is_enabled(settings=None):
	settings = settings or get_settings()
	return bool(cint(settings.get("enable_multi_warehouse")) and settings.get("warehouse_sources"))


def is_source_visible_here(source_row):
	"""Multi-site: a source can be restricted to B2B or to public sites.

	Falls back to visible when the instance has no Website Profile (single
	site) or the profile does not say whether it is B2B.
	"""
	visibility = source_row.get("visibility") or "All sites"
	if visibility == "All sites":
		return True

	profile = getattr(frappe.local, "website_profile_doc", None)
	if not profile:
		return True

	is_b2b = cint(profile.get("b2b_only"))
	if visibility == "B2B sites only":
		return bool(is_b2b)
	if visibility == "Public sites only":
		return not is_b2b
	return True


def get_source_rows(settings=None, all_sites=False):
	"""Configured sources, filtered to the ones visible on the current site."""
	settings = settings or get_settings()
	rows = settings.get("warehouse_sources") or []
	if all_sites:
		return rows
	return [row for row in rows if is_source_visible_here(row)]


def get_source_map(settings=None):
	"""{warehouse: source row} for every configured source, site-wide.

	Deliberately unfiltered: a cart line already placed on a source hidden on
	the current site must still resolve its label, lead time and supplier.
	Only the display list (get_item_warehouse_sources) applies visibility.
	"""
	return {row.warehouse: row for row in get_source_rows(settings, all_sites=True)}


def get_source_for_warehouse(warehouse, settings=None):
	if not warehouse:
		return None
	return get_source_map(settings).get(warehouse)


def get_source_label(warehouse, settings=None):
	"""Shopper-facing label of a warehouse, falling back to its name."""
	row = get_source_for_warehouse(warehouse, settings)
	if row and row.display_label:
		return row.display_label
	if warehouse:
		return frappe.get_cached_value("Warehouse", warehouse, "warehouse_name") or warehouse
	return None


def get_primary_warehouse(item_code):
	"""The item's own website_warehouse, template fallback for variants.

	The item's own page first, then its model's.
	"""
	warehouse = frappe.db.get_value("Website Item", {"item_code": item_code}, "website_warehouse")
	if warehouse:
		return warehouse

	template = frappe.db.get_value("Item", item_code, "variant_of")
	if template and template != item_code:
		return frappe.db.get_value("Website Item", {"item_code": template}, "website_warehouse")
	return None


def get_bin_quantity(item_code, warehouse):
	"""What a warehouse can still sell of a stock item, in its sales unit: what it holds less what orders reserved,
	orders not confirmed yet hold, the till sold and not yet consolidated, and expired batches. A group is the sum of its
	warehouses, none below zero."""
	from erpnext.accounts.doctype.pos_invoice.pos_invoice import get_pos_reserved_qty

	# commera.catalog.grid, which it imports, reads this engine.
	from commera.catalog.stock import get_held_qtys
	from commera.webshop_catalog import stock

	if not warehouse or not frappe.db.get_value("Item", item_code, "is_stock_item"):
		return 0.0
	total, leaves = 0.0, stock.get_leaf_warehouses(warehouse)
	for leaf in leaves:
		held = frappe.db.get_value(
			"Bin", {"item_code": item_code, "warehouse": leaf}, ["actual_qty", "reserved_qty"]
		) or (0, 0)
		unconfirmed = get_held_qtys([item_code], leaf).get(item_code, 0)
		if flt(held[0]) <= 0 and flt(held[1]) <= 0 and not unconfirmed:
			continue
		taken = (
			flt(held[1])
			+ unconfirmed
			+ flt(get_pos_reserved_qty(item_code, leaf))
			+ stock.get_held_for_other_lines([item_code], leaf).get(item_code, 0)
			+ stock.get_expired_batch_qtys([item_code], leaf).get(item_code, 0)
		)
		free = flt(held[0]) - taken
		# What the shop owes here comes from the other warehouses of the group (stock.get_owed_to_shoppers).
		is_shared = free < 0 and len(leaves) > 1
		owed = stock.get_owed_to_shoppers([item_code], leaf) if is_shared else {}
		total += max(free, -owed.get(item_code, 0))
	total = max(0, total)
	return total / stock.get_sales_unit_factors([item_code]).get(item_code, 1) if total else 0.0


def get_source_qty(item_code, source_row):
	"""Available quantity of one source for one item.

	Warehouse Bin reuses the historical stock computation (expired batches and
	POS reservations included). Item Field reads a numeric field on Item — no
	Bin, no valued stock.
	"""
	if source_row.get("stock_basis") == "Item Field":
		fieldname = source_row.get("stock_field")
		if not fieldname or not frappe.get_meta("Item").has_field(fieldname):
			return 0.0
		return flt(frappe.db.get_value("Item", item_code, fieldname) or 0)

	return get_bin_quantity(item_code, source_row.warehouse)


def _get_item_mode_and_custom(item_code):
	"""(mode, [custom warehouses]) of the Website Item owning item_code."""
	website_item = frappe.db.get_value(
		"Website Item",
		{"item_code": item_code},
		["name", "warehouse_sources_mode"],
		as_dict=True,
	)
	if not website_item:
		# Variant without its own Website Item: follow the template's mode.
		template = frappe.db.get_value("Item", item_code, "variant_of")
		if template and template != item_code:
			return _get_item_mode_and_custom(template)
		return MODE_AUTO, []

	mode = website_item.warehouse_sources_mode or MODE_AUTO
	custom = []
	if mode == MODE_CUSTOM:
		custom = [
			d.warehouse
			for d in frappe.get_cached_doc("Website Item", website_item.name).get(
				"additional_warehouse_sources"
			)
			or []
		]
	return mode, custom


def get_item_warehouse_sources(item_code, settings=None, with_stock=True):
	"""Ordered list of the stock sources this item exposes on the webshop.

	Each entry: warehouse, label, is_primary, is_supplier_source, supplier,
	stock_qty, in_stock, lead_days, estimated_delivery (ISO date).
	Empty list when the feature is off or the item is not a stock item —
	callers then keep the historical single-warehouse path.
	"""
	settings = settings or get_settings()
	if not is_enabled(settings):
		return []

	if not cint(frappe.db.get_value("Item", item_code, "is_stock_item")):
		return []

	mode, custom_warehouses = _get_item_mode_and_custom(item_code)
	if mode == MODE_OFF:
		return []

	primary_warehouse = get_primary_warehouse(item_code)
	source_map = get_source_map(settings)
	sources = []

	def make_entry(warehouse, row, is_primary):
		qty = 0.0
		if with_stock:
			if row:
				qty = get_source_qty(item_code, row)
			elif warehouse:
				qty = get_bin_quantity(item_code, warehouse)
		return frappe._dict(
			{
				"warehouse": warehouse,
				"label": (row.display_label if row else None) or get_source_label(warehouse, settings),
				"is_primary": 1 if is_primary else 0,
				"is_supplier_source": cint(row.is_supplier_source) if row else 0,
				"supplier": row.supplier if row else None,
				"stock_qty": qty,
				"in_stock": 1 if qty > 0 else 0,
				"lead_days": estimate_lead_days(row) if row else 0,
				"estimated_delivery": str(estimate_delivery_date(row)) if row else None,
			}
		)

	# The primary source is always listed first, configured or not.
	if primary_warehouse:
		sources.append(make_entry(primary_warehouse, source_map.get(primary_warehouse), is_primary=True))

	for row in get_source_rows(settings):
		if row.warehouse == primary_warehouse:
			continue
		if mode == MODE_CUSTOM:
			if row.warehouse not in custom_warehouses:
				continue
			sources.append(make_entry(row.warehouse, row, is_primary=False))
		else:
			# Auto mode: only sources flagged for automatic exposure, and only
			# when they actually hold stock for this item.
			if not cint(row.auto_enable_if_stock):
				continue
			entry = make_entry(row.warehouse, row, is_primary=False)
			if entry.stock_qty > 0:
				sources.append(entry)

	return sources


def get_allowed_warehouses(item_code, settings=None):
	"""Warehouses a cart line of this item may legitimately target."""
	return [s.warehouse for s in get_item_warehouse_sources(item_code, settings)]


def resolve_target_warehouse(item_code, qty, settings=None):
	"""Source auto-picked when the shopper did not choose one.

	First source (settings order, primary first) covering the full quantity —
	"switch entirely to the source that covers" rather than splitting. Falls
	back to the primary warehouse when none covers.
	"""
	settings = settings or get_settings()
	sources = get_item_warehouse_sources(item_code, settings)
	if not sources:
		return get_primary_warehouse(item_code)

	for source in sources:
		if flt(source.stock_qty) >= flt(qty):
			return source.warehouse

	return sources[0].warehouse


def get_aggregate_stock(item_code, settings=None):
	"""Stock summed over all exposed sources (grid / list badge).

	Returns the same shape as get_web_item_qty_in_stock, or None when the
	feature does not apply to this item (caller keeps the historical path).
	"""
	sources = get_item_warehouse_sources(item_code, settings)
	if not sources:
		return None

	total = sum(flt(s.stock_qty) for s in sources)
	return frappe._dict({"in_stock": 1 if total > 0 else 0, "stock_qty": total, "is_stock_item": 1})


@frappe.whitelist()
def get_configured_sources():
	"""Sources of the settings table, for the desk bulk action."""
	frappe.only_for(("System Manager", "Website Manager", "Item Manager"))
	return [
		{
			"warehouse": row.warehouse,
			"label": row.display_label or row.warehouse,
			"is_supplier_source": cint(row.is_supplier_source),
		}
		for row in get_source_rows(all_sites=True)
	]


@frappe.whitelist()
def bulk_set_item_source(website_items, warehouse, action="add"):
	"""Desk bulk action: show/hide one stock source on several Website Items.

	Switches the items to "Custom" mode, where they display exactly the
	sources listed on them. Removing the last source of an item leaves it in
	Custom mode with its primary warehouse only.
	"""
	frappe.only_for(("System Manager", "Website Manager", "Item Manager"))

	if isinstance(website_items, str):
		website_items = frappe.parse_json(website_items)
	if not website_items:
		return {"updated": 0}

	if warehouse not in get_source_map():
		frappe.throw(_("{0} is not a configured warehouse source").format(warehouse))

	updated = 0
	for name in website_items:
		doc = frappe.get_doc("Website Item", name)
		doc.check_permission("write")
		existing = [d.warehouse for d in doc.get("additional_warehouse_sources") or []]

		if action == "add":
			if doc.warehouse_sources_mode == MODE_CUSTOM and warehouse in existing:
				continue
			doc.warehouse_sources_mode = MODE_CUSTOM
			if warehouse not in existing:
				doc.append("additional_warehouse_sources", {"warehouse": warehouse})
		else:
			if doc.warehouse_sources_mode != MODE_CUSTOM and warehouse not in existing:
				# Auto mode: pin the current list minus this source, so the
				# removal survives the auto-enable switch.
				doc.warehouse_sources_mode = MODE_CUSTOM
			doc.set(
				"additional_warehouse_sources",
				[d for d in doc.get("additional_warehouse_sources") or [] if d.warehouse != warehouse],
			)

		doc.flags.ignore_mandatory = True
		doc.save()
		updated += 1

	# No explicit commit: Frappe commits the request on its own. Committing
	# here would also escape any surrounding transaction (tests, bulk jobs).
	return {"updated": updated}


def decorate_cart_line(line, settings=None):
	"""Attach shopper-facing source metadata to a Quotation/Sales Order line."""
	settings = settings or get_settings()
	row = get_source_for_warehouse(line.get("warehouse"), settings)
	# //// Neoffice — a gift card has no stock and no source: the cart, the order summary and the thank-you page
	# //// printed "Store — delivery in ~3 days" under one (2026-09-13).
	code = line.get("item_code")
	if code and frappe.db.get_value("Website Item", {"item_code": code}, "is_gift_card"):
		line.warehouse_source_label = None
		line.delivery_lead_days = None
		line.estimated_delivery = None
		return line
	line.warehouse_source_label = get_source_label(line.get("warehouse"), settings)
	if row:
		line.delivery_lead_days = estimate_lead_days(row)
		line.estimated_delivery = str(estimate_delivery_date(row))
	return line
