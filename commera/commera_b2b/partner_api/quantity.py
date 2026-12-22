# //// Neoffice — added file (no upstream equivalent). The stock quantity the partner API tells.
"""The stock a key reads: a word and, when the access allows, a quantity, counted in the warehouses the merchant chose
(none chosen: the quantity the shop itself promises its visitors)."""

import frappe
from frappe.utils import flt

from commera.plugin_events import get_ecommerce_warehouse
from commera.utils import get_available_stocks

DOCTYPE = "Commera Partner Access"
IN_STOCK, BACKORDER, OUT_OF_STOCK = "in_stock", "backorder", "out_of_stock"


def warehouses_of(access: str) -> list[str]:
	"""The warehouses chosen for this access, in the order they were written; empty means the shop's own."""
	return frappe.get_all(
		"Commera Partner Warehouse",
		filters={"parent": access, "parenttype": DOCTYPE},
		pluck="warehouse",
		order_by="idx",
	)


def levels(codes, warehouses=None) -> dict:
	"""{item code: frappe._dict(availability=<word>, qty=<number or None>)}; no number where the shop does not count."""
	codes = list(dict.fromkeys(code for code in codes or [] if code))
	if not codes:
		return {}
	held = {code: frappe._dict(qty=0.0, unlimited=False, backorder=False) for code in codes}
	for warehouse in list(dict.fromkeys(warehouses or [])) or [get_ecommerce_warehouse()]:
		for code, detail in get_available_stocks(codes, warehouse).items():
			if code not in held:
				continue
			held[code].qty += max(flt(detail.get("stock_qty")), 0)
			held[code].unlimited = held[code].unlimited or bool(detail.get("unlimited"))
			held[code].backorder = held[code].backorder or bool(detail.get("backorder"))
	found = {}
	for code, level in held.items():
		if level.backorder:
			found[code] = frappe._dict(availability=BACKORDER, qty=level.qty)
		elif level.unlimited:
			found[code] = frappe._dict(availability=IN_STOCK, qty=None)
		elif level.qty > 0:
			found[code] = frappe._dict(availability=IN_STOCK, qty=level.qty)
		else:
			found[code] = frappe._dict(availability=OUT_OF_STOCK, qty=0.0)
	return found


def number(qty):
	"""A quantity as a JSON number: 12, not 12.0; null where the shop does not count."""
	if qty is None:
		return None
	value = flt(qty, 3)
	return int(value) if value == int(value) else value
