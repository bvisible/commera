# //// Neoffice — added file (no upstream equivalent)

"""What an Item Attribute is in the shop, said on the attribute: a colour shows as dots, a size makes no page.
Its name decides nothing, save the attributes Commera creates and writes itself."""

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import cstr

from commera.catalog.swatches import COLOUR_ATTRIBUTE, DUPLICATE_COLOUR_ATTRIBUTE

FIELD = "custom_shop_option_kind"
COLOUR = "Colour"
SIZE = "Size"
KINDS = (COLOUR, SIZE)
# Commera's own: the samples, the CSV import and the hidden size of a page write these.
OWN_ATTRIBUTES = {COLOUR_ATTRIBUTE: COLOUR, DUPLICATE_COLOUR_ATTRIBUTE: COLOUR, "Size": SIZE}
OWN_KINDS = {name.casefold(): kind for name, kind in OWN_ATTRIBUTES.items()}


def get_designations() -> dict[str, str]:
	"""{attribute: kind} of every attribute someone designated."""
	if not frappe.db.has_column("Item Attribute", FIELD):
		return {}
	return dict(
		frappe.get_all("Item Attribute", filters={FIELD: ["in", KINDS]}, fields=["name", FIELD], as_list=True)
	)


def resolve_kind(attribute: str | None, designations: dict) -> str:
	name = cstr(attribute).strip()
	return designations.get(name) or OWN_KINDS.get(name.casefold(), "")


def is_own_attribute(attribute: str) -> bool:
	return cstr(attribute).strip().casefold() in OWN_KINDS


def get_kind(attribute: str | None) -> str:
	"""One attribute's kind, read from its cached document: the feed asks once per variant."""
	name = cstr(attribute).strip()
	stored = frappe.get_cached_value("Item Attribute", name, FIELD) if name else None
	return stored or OWN_KINDS.get(name.casefold(), "")


def is_colour_attribute(attribute: str | None) -> bool:
	return get_kind(attribute) == COLOUR


def is_size_attribute(attribute: str | None) -> bool:
	return get_kind(attribute) == SIZE


def get_attributes_of_kind(kind: str) -> list[str]:
	"""Every attribute of this kind, the designated ones first, in one query: the shop's pages ask."""
	has_field = frappe.db.has_column("Item Attribute", FIELD)
	rows = frappe.get_all(
		"Item Attribute",
		or_filters=[["name", "in", list(OWN_ATTRIBUTES)]] + ([[FIELD, "=", kind]] if has_field else []),
		fields=["name", FIELD] if has_field else ["name"],
		order_by="name asc",
	)
	found = [row for row in rows if (row.get(FIELD) or OWN_KINDS.get(row.name.casefold())) == kind]
	return [row.name for row in sorted(found, key=lambda row: not row.get(FIELD))]


def get_shop_attribute(kind: str) -> str:
	"""The attribute the shop writes this kind into: the designated one most items carry, else its own."""
	named = [name for name, found in get_designations().items() if found == kind]
	if not named:
		return COLOUR_ATTRIBUTE if kind == COLOUR else SIZE
	# Frappe 16 refuses an SQL function written as a string in `get_all` fields, and Frappe 15 has no dict form of it:
	# the query builder says it the same on both.
	table = frappe.qb.DocType("Item Variant Attribute")
	uses = dict(
		frappe.qb.from_(table)
		.select(table.attribute, Count(table.name))
		.where(table.attribute.isin(named))
		.groupby(table.attribute)
		.run()
	)
	return min(named, key=lambda name: (-uses.get(name, 0), name))


def designate_default_attributes(setup_args=None):
	"""Filled in once where nothing is said: ERPNext names its Size and Colour presets in the site's language when
	it sets a site up, and an attribute with swatches is a colour. The merchant changes it on the attribute."""
	if not frappe.db.has_column("Item Attribute", FIELD):
		return
	language = frappe.db.get_single_value("System Settings", "language")
	wanted = dict.fromkeys(frappe.get_all("Swatch", pluck="attribute", distinct=True), COLOUR)
	for preset, kind in (("Colour", COLOUR), ("Size", SIZE)):
		wanted.setdefault(preset, kind)
		wanted.setdefault(_(preset, lang=language), kind)
	designations = get_designations()
	for name, kind in wanted.items():
		if name not in designations and frappe.db.exists("Item Attribute", name):
			frappe.db.set_value("Item Attribute", name, FIELD, kind)
