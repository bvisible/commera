# //// Neoffice — added file (no upstream equivalent)
"""A used unit is sold when it went out and nothing of it is left in any warehouse, orders and till sales counted.
One never received, or that waits in a warehouse the shop does not sell from, is only out of stock."""

import frappe
from frappe.query_builder import DocType
from frappe.utils import create_batch, cstr, flt

from commera.webshop_catalog.stock import IN_CLAUSE_CHUNK_SIZE

PAGE = "Style Attribute Variant"
CACHE_DOMAINS = ("stock", "catalog")


def get_sold_items(item_codes) -> set[str]:
	"""The used units among `item_codes` that somebody has bought."""
	from commera.catalog.stock import get_pos_reserved_qtys
	from commera.webshop_catalog.condition import get_conditions

	used = list(get_conditions(item_codes))
	if not used:
		return set()
	counted = get_counted_items(used)
	still_here, asked_for = set(), set()
	for warehouse, bins in get_bins_by_warehouse(counted).items():
		sold_at_the_till = get_pos_reserved_qtys([row.item_code for row in bins], warehouse)
		for row in bins:
			taken = flt(row.reserved_qty) + flt(sold_at_the_till.get(row.item_code))
			if flt(row.actual_qty) > taken:
				still_here.add(row.item_code)
			if taken > 0:
				asked_for.add(row.item_code)
	gone = [item_code for item_code in counted if item_code not in still_here]
	return asked_for.intersection(gone) | get_delivered_items(gone)


def get_counted_items(item_codes: list[str]) -> list[str]:
	"""Those whose stock is counted: nothing says of the others that they are gone."""
	counted = []
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		filters = {"name": ("in", chunk), "is_stock_item": 1, "delivered_by_supplier": 0}
		counted += frappe.get_all("Item", filters=filters, pluck="name")
	return counted


def get_bins_by_warehouse(item_codes: list[str]) -> dict[str, list]:
	bins = {}
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			"Bin",
			filters={"item_code": ("in", chunk)},
			fields=["item_code", "warehouse", "actual_qty", "reserved_qty"],
		):
			bins.setdefault(row.warehouse, []).append(row)
	return bins


def get_delivered_items(item_codes: list[str]) -> set[str]:
	"""Those of which a piece has already gone out of a warehouse."""
	delivered = set()
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		delivered |= set(
			frappe.get_all(
				"Stock Ledger Entry",
				filters={"item_code": ("in", chunk), "actual_qty": ("<", 0), "is_cancelled": 0},
				pluck="item_code",
				distinct=True,
			)
		)
	return delivered


def get_gone_pages() -> list[str]:
	"""The published pages with nothing but sold units. Kept until the stock or the catalogue changes."""
	from commera.storefront.cache import get_epoch_cached

	return get_epoch_cached("gone_pages", (), CACHE_DOMAINS, find_gone_pages, ttl=300)


def find_gone_pages() -> list[str]:
	from commera.webshop_catalog.occasions import variant_is_used

	page, size = DocType(PAGE), DocType("Color Size Item")
	rows = (
		frappe.qb.from_(page)
		.inner_join(size)
		.on((size.parent == page.name) & (size.parenttype == PAGE))
		.select(page.name, size.item_code)
		.where((page.is_published == 1) & variant_is_used(page))
	).run()
	sold = get_sold_items({cstr(item_code) for _name, item_code in rows})
	return sorted({name for name, _code in rows} - {name for name, code in rows if cstr(code) not in sold})


def page_is_there(page):
	"""The condition on the product page table `page` that leaves the sold units out, or None when there is none."""
	return page.name.notin(gone) if (gone := get_gone_pages()) else None


def keep_for_sale(query, page):
	"""`query`, a read of the product page table `page`, without what this request's shop does not sell and the sold units."""
	from commera import shop

	for condition in (shop.page_condition(page), page_is_there(page)):
		if condition is not None:
			query = query.where(condition)
	return query


def leave_out_of_index(clauses: list[str], params: list, prefix: str) -> None:
	"""Leave the sold units out of a read of the search index, which does not hold the stock."""
	if gone := get_gone_pages():
		# One JSON parameter: SQLite caps how many a query takes.
		clauses.append(f" AND {prefix}doc_id NOT IN (SELECT value FROM json_each(?))")
		params.append(frappe.as_json([f"{PAGE}:{name}" for name in gone]))


def leave_out_gone(names) -> list[str]:
	"""Those of `names` that are still for sale, in their order."""
	gone = set(get_gone_pages())
	return [name for name in names if name not in gone]


def leave_gone_out_of(filters: dict) -> dict:
	"""`filters` of a read of product pages (shop.leave_out_unsold), without the sold units either."""
	if not (gone := get_gone_pages()):
		return filters
	_operator, left_out = filters.get("name") or ("not in", [])
	return {**filters, "name": ["not in", sorted({*left_out, *gone})]}
