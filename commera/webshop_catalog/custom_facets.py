# //// Neoffice — added file (no upstream equivalent)
"""The filters the merchant names himself in the list "Filters shown" (Commera Settings): a field of his
products (gender, material…) or an Item Attribute, a list of boxes in the address (`?f_neo_gender=Men,Women`)."""

import hashlib
import re

import frappe
from frappe import _
from frappe.query_builder import DocType
from pypika.terms import Field

from commera.webshop_catalog import filter_layout
from commera.webshop_catalog.facet_cache import cached_facet

PREFIX = "f_"
PAGE = "Style Attribute Variant"
# The doctypes whose fields can filter, in the order a word is looked for in them, with the column that names the Item.
SOURCES = {"Item": "name", "Website Item": "item_code"}
FIELD_TYPES = ("Link", "Select", "Data")
# The fields of ERPNext and of the apps that describe a product to a shopper. Every other one is the shop's own business
# (its supplier's reference, its warehouse, its customer): a filter would print its values to anyone.
PUBLIC_FIELDS = (
	"alcohol_origin",
	"condition_grade",
	"country_of_origin",
	"default_item_manufacturer",
	"item_condition",
	"neo_collection",
	"neo_gender",
	"warranty_period",
)
# What a field the merchant made himself may link to, besides the lists he made himself.
PUBLIC_LINKS = (
	"Brand",
	"Color",
	"Country",
	"Item Attribute",
	"Item Attribute Value",
	"Item Group",
	"Manufacturer",
	"UOM",
)
VALUE_LIMIT = 100
CACHE_DOMAINS = ("catalog", "prices", "stock", "discounts", "shop")
CACHE_SECONDS = 300
LOCAL = "commera_custom_facets"


def normalize(word: str) -> str:
	return filter_layout.normalize_filter_name(word)


def get_key_of(name: str) -> str:
	"""The key a field or an attribute gives its filter: `f_` and its name's letters and digits, in lower case."""
	plain = re.sub(r"[^a-z0-9]+", "_", normalize(name)).strip("_")
	return f"{PREFIX}{plain[:40] or hashlib.md5(name.encode(), usedforsecurity=False).hexdigest()[:8]}"


def is_source_here(doctype: str) -> bool:
	"""A webshop taken off the site can leave its table without its DocType: both are asked."""
	return bool(frappe.db.exists("DocType", doctype, cache=True)) and frappe.db.table_exists(doctype)


def get_source_fields(doctype: str) -> list:
	# Imported here: catalog.media, which it needs, imports commera.catalog.grid, which imports this module.
	from commera.webshop_catalog.shop_sheet import CONDITION_FIELDS

	if not is_source_here(doctype):
		return []
	return [
		field
		for field in frappe.get_meta(doctype).fields
		if field.fieldtype in FIELD_TYPES
		and not field.hidden
		and is_public(field)
		# What is left of the webshop's on the Item says nothing any more.
		and not (doctype == "Item" and field.fieldname in CONDITION_FIELDS)
		and frappe.db.has_column(doctype, field.fieldname)
	]


def is_public(field) -> bool:
	"""Whether a shopper may read a field's values: a field known to describe a product, or one the merchant added to his
	items himself (`create_custom_fields` marks an app's as generated, a fixture names its module)."""
	if field.fieldname in PUBLIC_FIELDS:
		return True
	if not field.get("is_custom_field") or field.get("is_system_generated") or field.get("module"):
		return False
	if field.fieldtype != "Link" or field.options in PUBLIC_LINKS:
		return True
	return bool(frappe.db.get_value("DocType", field.options, "custom"))


def find_field(word: str):
	"""The (doctype, field) a word names: by the field's name or its label, the Item before the Website Item."""
	wanted = normalize(word)
	for doctype in SOURCES:
		for field in get_source_fields(doctype):
			names = {field.fieldname, field.label or "", _(field.label or "")}
			if wanted in {normalize(name) for name in names if name}:
				return doctype, field
	return None


def find_attribute(word: str) -> str | None:
	wanted = normalize(word)
	for name in frappe.get_all("Item Attribute", pluck="name"):
		if normalize(name) == wanted:
			return name
	return None


def resolve(word: str) -> dict | None:
	"""What a word of the list names, as a filter: `{key, kind, label, doctype, field, options, translated}`; None when
	it names nothing. A field wins over an attribute of the same name."""
	if found := find_field(word):
		doctype, field = found
		is_select = field.fieldtype == "Select"
		return {
			"key": get_key_of(field.fieldname),
			"kind": "field",
			"label": _(field.label or field.fieldname),
			"doctype": doctype,
			"field": field.fieldname,
			"options": [option for option in (field.options or "").split("\n") if option]
			if is_select
			else [],
			"translated": is_select,
		}
	if attribute := find_attribute(word):
		return {
			"key": get_key_of(f"attribute {attribute}"),
			"kind": "attribute",
			"label": _(attribute),
			"attribute": attribute,
			"options": [],
			"translated": False,
		}
	return None


def get_state() -> dict:
	"""`{"definitions": {key: filter}, "by_word": {word: key}}` for the words of the merchant's list that name a field
	or an attribute, in his order. Nothing is read from the schema while the list holds only standard filters."""
	words = [
		word for word in filter_layout.get_words() if not filter_layout.FILTER_NAMES.get(normalize(word))
	]
	if not words:
		return {"definitions": {}, "by_word": {}}
	stamp = (
		tuple(words),
		*(len(frappe.get_meta(doctype).fields) for doctype in SOURCES if is_source_here(doctype)),
		frappe.db.count("Item Attribute"),
	)
	kept = getattr(frappe.local, LOCAL, None)
	if kept and kept[0] == stamp:
		return kept[1]
	definitions, by_word = {}, {}
	for word in words:
		if (definition := resolve(word)) and definition["key"] not in definitions:
			definitions[definition["key"]] = definition
			by_word[normalize(word)] = definition["key"]
	state = {"definitions": definitions, "by_word": by_word}
	setattr(frappe.local, LOCAL, (stamp, state))
	return state


def get_definitions() -> dict[str, dict]:
	return get_state()["definitions"]


def get_key(word: str) -> str | None:
	"""The key of the filter a word of the list names, None when it names no field and no attribute."""
	return get_state()["by_word"].get(normalize(word))


def get_keys() -> list[str]:
	return list(get_definitions())


def get_labels() -> dict[str, str]:
	return {key: definition["label"] for key, definition in get_definitions().items()}


def get_label(key: str, value: str) -> str:
	"""A value as a shopper reads it: a Select's words are translated, the others are what the catalogue holds."""
	definition = get_definitions().get(key)
	return _(value) if definition and definition["translated"] else value


def get_asked(filters) -> dict[str, list[str]]:
	"""The boxes ticked, `{key: values}`, for the filters the merchant still lists."""
	asked = (filters or {}).get("fields") or {}
	definitions = get_definitions()
	return {
		key: [str(value) for value in values]
		for key, values in asked.items()
		if values and key in definitions
	}


def is_asked(filters) -> bool:
	return bool(get_asked(filters))


def get_codes(definition: dict, values: list[str]):
	"""The Item codes that carry one of `values`, as a subquery."""
	if definition["kind"] == "attribute":
		attribute = DocType("Item Variant Attribute")
		return (
			frappe.qb.from_(attribute)
			.select(attribute.parent)
			.where(
				(attribute.parenttype == "Item")
				& (attribute.attribute == definition["attribute"])
				& attribute.attribute_value.isin(values)
			)
		)
	source = DocType(definition["doctype"])
	return (
		frappe.qb.from_(source)
		.select(Field(SOURCES[definition["doctype"]], table=source))
		.where(Field(definition["field"], table=source).isin(values))
	)


def variant_matches(variant, key: str, values: list[str]):
	"""The criterion on `Style Attribute Variant`: its Item (a field) or one of its sizes carries one of `values`."""
	definition = get_definitions()[key]
	codes = get_codes(definition, values)
	size = DocType("Color Size Item")
	of_sizes = (
		frappe.qb.from_(size)
		.select(size.parent)
		.where((size.parenttype == PAGE) & size.item_code.isin(codes))
	)
	criterion = variant.name.isin(of_sizes)
	if definition["kind"] == "field":
		criterion = criterion | variant.item_style.isin(codes)
	return criterion


def get_pairs(definition: dict, filters: dict) -> list[tuple[str, str]]:
	"""(value, page) for every visible page that carries a value, under `filters`."""
	from commera.catalog.grid import get_product_base_query

	variant, size = DocType(PAGE), DocType("Color Size Item")

	def visible():
		return get_product_base_query(filters, join_sizes=False, join_item=False)

	def of_sizes():
		return visible().inner_join(size).on((size.parent == variant.name) & (size.parenttype == PAGE))

	if definition["kind"] == "attribute":
		attribute = DocType("Item Variant Attribute")
		return (
			of_sizes()
			.inner_join(attribute)
			.on(
				(attribute.parent == size.item_code)
				& (attribute.parenttype == "Item")
				& (attribute.attribute == definition["attribute"])
			)
			.where(attribute.attribute_value.notnull() & (attribute.attribute_value != ""))
			.select(attribute.attribute_value, variant.name)
			.distinct()
			.run()
		)
	# The grid may hold the Item already (a brand or a text asked): this one is joined under its own name.
	source = DocType(definition["doctype"], alias="custom_source")
	column = Field(SOURCES[definition["doctype"]], table=source)
	field = Field(definition["field"], table=source)
	has_value = field.notnull() & (field != "")
	by_item = visible().inner_join(source).on(column == variant.item_style).where(has_value)
	by_size = of_sizes().inner_join(source).on(column == size.item_code).where(has_value)
	return [
		*by_item.select(field, variant.name).distinct().run(),
		*by_size.select(field, variant.name).distinct().run(),
	]


def shape(definition: dict, pairs: list[tuple[str, str]]) -> list[dict]:
	"""The values with the visible pages that carry each, a page once: a Select's in the order of its options, the
	others in the order sizes are sorted (numbers by value, letters as sizes go, the rest by name)."""
	from commera.catalog.option_rules import size_sort_key

	pages_by_value: dict[str, set[str]] = {}
	for value, page in pairs:
		pages_by_value.setdefault(value, set()).add(page)
	if options := definition["options"]:
		order = {option: place for place, option in enumerate(options)}
		values = sorted(pages_by_value, key=lambda value: (order.get(value, len(order)), value))
	else:
		values = sorted(pages_by_value, key=size_sort_key)
	return [
		{"value": value, "label": get_label(definition["key"], value), "count": len(pages_by_value[value])}
		for value in values[:VALUE_LIMIT]
	]


def get_facets(filters: dict) -> dict:
	"""`{key: [{value, label, count}]}` for each filter the merchant lists whose values some visible page carries; `{}`
	when the list is a text search. A list of boxes counts under every filter but its own."""
	if filters.get("search"):
		return {}
	facets = {}
	for key, definition in get_definitions().items():
		narrowed = {name: value for name, value in filters.items() if name != "fields"}
		if others := {name: values for name, values in get_asked(filters).items() if name != key}:
			narrowed["fields"] = others
		options = cached_facet(
			f"custom_facet_{key}",
			narrowed,
			CACHE_DOMAINS,
			lambda definition=definition, narrowed=narrowed: shape(
				definition, get_pairs(definition, narrowed)
			),
			ttl=CACHE_SECONDS,
		)
		if options:
			facets[key] = options
	return facets
