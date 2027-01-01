# //// Neoffice — added file (no upstream equivalent)
"""The option rows of a page (Taille = M), which the filters of a list read. A size added straight to its page has none."""

import frappe
from frappe.utils import now

from commera.catalog.option_rules import (
	DEFAULT_SIZE_VALUE,
	MAX_PRODUCT_OPTIONS,
	OPTION_VALUES_FIELD,
	SIZE_ATTRIBUTE,
	VARIANT_OPTION_VALUE,
	ensure_attribute_exists,
)

PAGE = "Style Attribute Variant"
SIZE_ROW = "Color Size Item"
FIELDS = [
	*("name", "creation", "modified", "owner", "modified_by", "idx", "parent", "parentfield", "parenttype"),
	*("item_code", "attribute", "value", "position"),
]


def add_missing_option_rows(pages: list[str] | None = None) -> list[str]:
	"""The rows of every size that has none, on these pages or on all; the names written, to be undone."""
	on_page = {"parenttype": PAGE, **({} if pages is None else {"parent": ["in", pages]})}
	idx, have = {}, set()
	for row in frappe.get_all(VARIANT_OPTION_VALUE, filters=on_page, fields=["parent", "item_code"]):
		idx[row.parent] = idx.get(row.parent, 0) + 1
		have.add((row.parent, row.item_code))
	sizes = [
		size
		for size in frappe.get_all(
			SIZE_ROW, filters=on_page, fields=["parent", "item_code"], order_by="parent asc, idx asc"
		)
		if size.item_code and (size.parent, size.item_code) not in have
	]
	if not sizes:
		return []

	options = get_options_by_size(sizes)
	if any(attribute == SIZE_ATTRIBUTE for found in options.values() for attribute, _value in found):
		ensure_attribute_exists(SIZE_ATTRIBUTE, DEFAULT_SIZE_VALUE, "OS")
	timestamp, user, rows = now(), frappe.session.user, []
	for (page, item_code), found in options.items():
		for position, (attribute, value) in enumerate(found, start=2):
			idx[page] = idx.get(page, 0) + 1
			name = frappe.generate_hash(length=10)
			written = (name, timestamp, timestamp, user, user, idx[page], page, OPTION_VALUES_FIELD, PAGE)
			rows.append((*written, item_code, attribute, value, position))
	frappe.db.bulk_insert(VARIANT_OPTION_VALUE, fields=FIELDS, values=rows)
	return [row[0] for row in rows]


def get_options_by_size(sizes: list[dict]) -> dict[tuple[str, str], list[tuple[str, str]]]:
	"""As the import writes them: the item's own attributes in its template's order, without the page's own."""
	pages = {
		page.name: page
		for page in frappe.get_all(
			PAGE,
			filters={"name": ["in", list({size.parent for size in sizes})]},
			fields=["name", "item_style", "configurator"],
		)
	}
	page_attributes = dict(
		frappe.get_all(
			"Style Attribute Configurator",
			filters={"name": ["in", list({page.configurator for page in pages.values()})]},
			fields=["name", "item_attribute"],
			as_list=True,
		)
	)
	attributes = {}
	codes = {size.item_code for size in sizes} | {page.item_style for page in pages.values()}
	for row in frappe.get_all(
		"Item Variant Attribute",
		filters={"parenttype": "Item", "parent": ["in", list(codes)]},
		fields=["parent", "attribute", "attribute_value"],
		order_by="parent asc, idx asc",
	):
		attributes.setdefault(row.parent, {})[row.attribute] = row.attribute_value

	options = {}
	for size in sizes:
		if not (page := pages.get(size.parent)):
			continue
		values = attributes.get(size.item_code, {})
		axes = [
			attribute
			for attribute in attributes.get(page.item_style, {})
			if attribute != page_attributes.get(page.configurator)
		][: MAX_PRODUCT_OPTIONS - 1]
		found = [(attribute, values[attribute]) for attribute in axes if values.get(attribute)]
		options[(size.parent, size.item_code)] = found or [(SIZE_ATTRIBUTE, DEFAULT_SIZE_VALUE)]
	return options
