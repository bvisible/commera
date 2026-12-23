# //// Neoffice — added file (no upstream equivalent). The stock quantity the partner API tells.
"""The stock a key reads: a word and, when the access allows, a quantity, counted in the warehouses the merchant chose
(none chosen: the quantity the shop itself promises its visitors; none left of those chosen: nothing)."""

import frappe
from frappe import _
from frappe.utils import flt
from frappe.utils.caching import redis_cache

from commera.plugin_events import get_ecommerce_warehouse
from commera.store_config import get_store_company
from commera.utils import get_available_stocks

DOCTYPE = "Commera Partner Access"
IN_STOCK, BACKORDER, OUT_OF_STOCK = "in_stock", "backorder", "out_of_stock"
# Where the ERP is told which warehouse holds goods in transit, in work or scrapped (Company since ERPNext 16).
ROLE_FIELDS = ("default_in_transit_warehouse", "default_wip_warehouse", "default_scrap_warehouse")
# The names ERPNext gives them itself when it makes a company, in the language of that day, without any mark on them.
MADE_WITH_THE_COMPANY = ("Goods In Transit", "Work In Progress")
# The documents that receive goods and set the refused ones apart.
REFUSING = ("Purchase Receipt", "Purchase Receipt Item", "Purchase Invoice", "Purchase Invoice Item")
REFUSING += ("Subcontracting Receipt", "Subcontracting Receipt Item")


@redis_cache(ttl=86400)
def get_made_names() -> list[str]:
	"""MADE_WITH_THE_COMPANY in every language the company may have been made in, whatever this request speaks."""
	languages = {"en", "de", "fr", "it", frappe.db.get_default("lang") or "en"}
	languages |= set(frappe.get_all("Language", filters={"enabled": 1}, pluck="name"))
	return sorted({_(label, language) for label in MADE_WITH_THE_COMPANY for language in languages})


@redis_cache(ttl=3600)
def get_reject_warehouses() -> list[str]:
	"""The warehouses that received the refused goods of a purchase, whether or not they are marked for it."""
	found = set()
	for doctype in REFUSING:
		# The DocType, not its table: a table can outlive it, and its fields are then nowhere to read.
		if not frappe.db.exists("DocType", doctype) or not frappe.get_meta(doctype).has_field(
			"rejected_warehouse"
		):
			continue
		found.update(
			frappe.get_all(
				doctype,
				filters={"rejected_warehouse": ["is", "set"], "docstatus": 1},
				pluck="rejected_warehouse",
				distinct=True,
				order_by="rejected_warehouse",
			)
		)
	return sorted(found)


def get_warehouses_with_a_role(company: str) -> set:
	named = set(get_reject_warehouses())
	for doctype, name in (("Company", company), ("Manufacturing Settings", "Manufacturing Settings")):
		fields = [field for field in ROLE_FIELDS if frappe.get_meta(doctype).has_field(field)]
		if fields:
			doc = frappe.get_cached_doc(doctype, name)
			named.update(doc.get(field) for field in fields if doc.get(field))
	return named


def get_warehouses_to_tell(names: list | None = None) -> list[str]:
	"""The warehouses whose stock a partner may be told (among `names` when given): the selling company's, without
	transit, work in progress nor rejects. The one the shop is set on always is."""
	company = get_store_company()
	if not company or (names is not None and not names):
		return []
	filters = {"company": company, "is_group": 0, "disabled": 0}
	if names is not None:
		filters["name"] = ["in", names]
	rows = frappe.get_all(
		"Warehouse",
		filters=filters,
		fields=["name", "warehouse_name", "warehouse_type", "is_rejected_warehouse"],
		order_by="name",
	)
	own, made, named = get_ecommerce_warehouse(), get_made_names(), get_warehouses_with_a_role(company)
	return [
		row.name
		for row in rows
		if row.name == own
		or not (
			row.warehouse_type == "Transit"
			or row.is_rejected_warehouse
			or row.warehouse_name in made
			or row.name in named
		)
	]


def get_chosen(access: str) -> list[str]:
	filters = {"parent": access, "parenttype": DOCTYPE}
	return frappe.get_all("Commera Partner Warehouse", filters=filters, pluck="warehouse", order_by="idx")


def warehouses_of(access: str) -> list[str] | None:
	"""The warehouses chosen for this access that may still be told, in the order they were written. None: none was
	chosen, the shop's own stock is told. Empty: none is left, and the shop's own was never granted."""
	if not (names := get_chosen(access)):
		return None
	told = set(get_warehouses_to_tell(names))
	return [name for name in names if name in told]


def barred_of(access: str) -> list[str]:
	"""Those chosen and barred since: disabled, moved to another company, turned into transit or rejects."""
	names = get_chosen(access)
	told = set(get_warehouses_to_tell(names))
	return [name for name in names if name not in told]


def levels(codes, warehouses=None) -> dict:
	"""{item code: frappe._dict(availability=<word>, qty=<number or None>)}; no number where the shop does not count."""
	codes = list(dict.fromkeys(code for code in codes or [] if code))
	if not codes:
		return {}
	held = {code: frappe._dict(qty=0.0, unlimited=False, backorder=False) for code in codes}
	for warehouse in [get_ecommerce_warehouse()] if warehouses is None else dict.fromkeys(warehouses):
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
