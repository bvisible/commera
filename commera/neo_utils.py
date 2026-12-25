# //// Neoffice — added file (no upstream equivalent)
"""The words of a search, a price that is a number, and the stock of several warehouses read at once."""

import math

import frappe
from frappe.query_builder import DocType
from frappe.utils import cint, create_batch, cstr, flt
from pypika.terms import Field

from commera import guest_gates
from commera import utils as upstream
from commera.store_config import IN_CLAUSE_CHUNK_SIZE


# A bound typed in an address may be "inf", "nan" or "1e400", which SQL reads as a column name.
def finite_price(value) -> float | None:
	"""The price a bound asks for, or None when it asks for none."""
	if value is None or value == "":
		return None
	number = flt(value)
	return number if math.isfinite(number) else None


# The filter that carries the pages the search index found for the words typed (search/engine_limits.match_first).
FOUND = "found_by_the_index"


def get_found(filters: dict):
	"""The condition of those pages; None when the index was not asked for them."""
	if FOUND not in filters:
		return None
	return DocType("Style Attribute Variant").name.isin(filters[FOUND] or [""])


def read_bounds(filters: dict) -> tuple[float | None, float | None]:
	return finite_price(filters.get("min_price")), finite_price(filters.get("max_price"))


def read_list_filters(filters: dict | None, sort_by: str = "default") -> tuple[dict | None, str]:
	"""The filters and the order of a list for this reader: none on a price the shop does not show them, and the pages the
	index finds for their words where only the database knows the prices."""
	from commera.search.engine_limits import match_first

	return match_first(*guest_gates.strip_price_oracles(filters, sort_by))


def word_condition(word):
	"""The pages one word of a search finds: in the fields the search index reads, or in a title translated."""
	style_attribute_variant = DocType("Style Attribute Variant")
	item = DocType("Item")
	condition = (
		(style_attribute_variant.display_name.like(f"%{word}%"))
		| (style_attribute_variant.attribute_value.like(f"%{word}%"))
		| (style_attribute_variant.name.like(f"%{word}%"))
		| (item.brand.like(f"%{word}%"))
		| (style_attribute_variant.item_group.like(f"%{word}%"))
		| (item.name.like(f"%{word}%"))
	)
	# and the text fields the merchant added to what the search reads (Commera Settings).
	for extra in content_field_conditions(word):
		condition |= extra
	# Short terms and indexes without the term's language land here, so translated titles match too.
	if (translated := upstream.translated_title_matches(word)) is not None:
		condition |= style_attribute_variant.name.isin(translated)
	# and the names the theme translated, in the language of its address
	from commera.localization.theme_store import matching_products

	if found := matching_products(word):
		condition |= style_attribute_variant.name.isin(found)
	return condition


def content_field_conditions(word):
	"""`word` in the fields the merchant added to the text the search reads, beyond the ones it always reads."""
	from commera.search.record_builder import DEFAULT_CONTENT_FIELDS, get_configured_content_fields

	style_attribute_variant = DocType("Style Attribute Variant")
	item = DocType("Item")
	configurator = DocType("Style Attribute Configurator")
	conditions = []
	for doctype, field in get_configured_content_fields():
		if (doctype, field) in DEFAULT_CONTENT_FIELDS:
			continue
		if doctype == "Style Attribute Variant":
			conditions.append(Field(field, table=style_attribute_variant).like(f"%{word}%"))
		elif doctype == "Item":
			conditions.append(Field(field, table=item).like(f"%{word}%"))
		elif doctype == "Style Attribute Configurator":
			found = (
				frappe.qb.from_(configurator)
				.select(configurator.name)
				.where(Field(field, table=configurator).like(f"%{word}%"))
			)
			conditions.append(style_attribute_variant.configurator.isin(found))
	return conditions


def get_warehouse_stocks(item_codes, warehouse):  # upstream's get_available_stocks, asked per warehouse
	"""Sellable qty per item code — one joined Item+Bin query (plus POS check only when open POS invoices exist)."""
	if not warehouse:
		warehouse = "website_warehouse"
	if not item_codes:
		return {}

	item_codes = list(dict.fromkeys(cstr(item_code) for item_code in item_codes))
	item_doctype = frappe.qb.DocType("Item")
	bin_doctype = frappe.qb.DocType("Bin")
	row_by_item_code = {}
	for item_code_chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		rows = (
			frappe.qb.from_(item_doctype)
			.left_join(bin_doctype)
			.on((bin_doctype.item_code == item_doctype.name) & (bin_doctype.warehouse == warehouse))
			.select(
				item_doctype.name.as_("item_code"),
				item_doctype.is_stock_item,
				item_doctype.delivered_by_supplier,
				bin_doctype.actual_qty,
				bin_doctype.reserved_qty,
			)
			.where(item_doctype.name.isin(item_code_chunk))
		).run(as_dict=True)
		row_by_item_code.update({cstr(row.item_code): row for row in rows})

	pos_reserved_by_item_code = upstream.get_pos_reserved_qtys(item_codes, warehouse)

	stock_by_item_code = {}
	for item_code in item_codes:
		row = row_by_item_code.get(item_code)
		actual_qty = (
			flt(row.actual_qty if row else 0)
			- flt(row.reserved_qty if row else 0)
			- flt(pos_reserved_by_item_code.get(item_code))
		)
		unlimited = bool(row and (cint(row.delivered_by_supplier) or not cint(row.is_stock_item)))
		stock_by_item_code[item_code] = {
			"stock_qty": actual_qty,
			"in_stock": int(unlimited or actual_qty > 0),
			"unlimited": int(unlimited),
		}
	return stock_by_item_code
