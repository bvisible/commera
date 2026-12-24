# //// Neoffice — added file (no upstream equivalent)
"""What our shop lists add to upstream's filters, one per attribute (option_filters.py): the merchant's own list of
filters and their order, the tags, the discount tranches and the fields he chose. The theme and Builder both read it."""

from frappe import _
from frappe.utils.data import cstr

from commera import option_kinds
from commera.webshop_catalog import custom_facets, discount_facet, filter_layout

OPTION_PREFIX = "option."  # upstream's option_filters.OPTION_PARAM_PREFIX: that module imports this one
# Upstream's lists of sizes and of colours, which its filters by attribute replace. The words the merchant writes for
# them still say where the attributes of that kind go.
REPLACED = ("sizes", "colors")
SLOT_OF_KIND = {option_kinds.SIZE: "sizes", option_kinds.COLOUR: "colors"}


def get_shopper_filters() -> tuple[str, ...]:
	"""Our filters a shopper ticks: with one of them, a value that finds nothing stays in the list, greyed out. A list
	the shop opens on what is in stock is narrowed by the shop, not by the shopper."""
	# It reads the catalogue, which reads this module.
	from commera.webshop_catalog.listing import opens_in_stock

	ours = ("tags", discount_facet.KEY, "fields")
	return ours if opens_in_stock() else (*ours, "in_stock")


def get_selected(form: dict) -> dict[str, list[str]]:
	"""The boxes of ours ticked in an address, by filter. Of the tranches, the highest one alone."""
	selected = {
		key: [value for value in cstr(form.get(key)).split(",") if value]
		for key in (*custom_facets.get_keys(), discount_facet.KEY, "tags")
	}
	selected[discount_facet.KEY] = discount_facet.get_asked_values(selected[discount_facet.KEY])
	return selected


def get_arguments(selected: dict) -> dict:
	"""The same boxes, as the product list (sdk/catalog.py) asks for them."""
	return {
		"tags": selected["tags"],
		"min_discount": discount_facet.get_widest_percent(selected[discount_facet.KEY]) or None,
		"fields": {key: selected[key] for key in custom_facets.get_keys()},
	}


def get_value_label(key: str, value: str) -> str:
	"""A ticked value as its box reads it: a tranche as "20% off or more", a Select's word translated."""
	if key == discount_facet.KEY:
		return discount_facet.get_label(value)
	return custom_facets.get_label(key, value) if key in custom_facets.get_definitions() else value


def get_items(rows: list[tuple], facets: dict) -> list[dict]:
	"""What a list draws, in the merchant's order: a key, and for a list of boxes its group
	`{key, label, options, kind}`. `rows` are upstream's filters: (parameter, label, values)."""
	shown = filter_layout.get_shown_filters()
	keys = filter_layout.get_facet_keys()
	designations = option_kinds.get_designations()
	slots: dict[str, list[dict]] = {}
	for key, label, values in rows:
		if not values:
			continue
		attribute = key.removeprefix(OPTION_PREFIX) if key.startswith(OPTION_PREFIX) else ""
		kind = get_kind(attribute, designations) if attribute else ""
		slot = key if key in keys else get_slot(attribute, kind, shown)
		slots.setdefault(slot, []).append({"key": key, "label": label, "options": values, "kind": kind})
	for slot, groups in slots.items():
		# The attributes a place is named after come before the others it takes.
		groups.sort(key=lambda group, slot=slot: SLOT_OF_KIND.get(group["kind"]) != slot)
	for group in filter_layout.get_facet_groups(facets):
		if group["key"] not in REPLACED:
			slots.setdefault(group["key"], [group])

	items = []
	for item in filter_layout.get_filter_items([{"key": slot} for slot in slots]):
		if "group" in item:
			items += [{"key": group["key"], "group": group} for group in slots[item["key"]]]
		else:
			items.append(item)
	return items


def get_kind(attribute: str, designations: dict) -> str:
	"""A size, a colour or neither: as designated on the attribute, else as the merchant names these filters."""
	if kind := option_kinds.resolve_kind(attribute, designations):
		return kind
	named = filter_layout.FILTER_NAMES.get(filter_layout.normalize_filter_name(attribute))
	return next((kind for kind, slot in SLOT_OF_KIND.items() if slot == named), "")


def get_slot(attribute: str, kind: str, shown: list[str]) -> str:
	"""The place of an attribute in the merchant's list: its own name when he wrote it, else the sizes or the colours.
	An attribute that is neither goes with the colours, where its values showed before; not listed, it is not drawn."""
	own = custom_facets.get_key_of(f"attribute {attribute}")
	return own if own in shown else SLOT_OF_KIND.get(kind, "colors")


def get_rows(rows: list[tuple], facets: dict) -> list[tuple]:
	"""Upstream's rows with ours, in the merchant's order: a Builder list has lists of boxes only."""
	groups = [item["group"] for item in get_items(rows, facets) if "group" in item]
	return [(group["key"], group["label"], group["options"]) for group in groups]


def get_theme_items(facets: dict) -> list[dict]:
	"""The items of the theme's own list, from the filters upstream's template draws."""
	options = facets.get("options") or []
	rows = [(f"{OPTION_PREFIX}{option['name']}", _(option["name"]), option["values"]) for option in options]
	return get_items([*rows, ("brands", _("Brand"), facets.get("brands"))], facets)


def get_undrawn(selected: dict, items: list[dict]) -> list[tuple[str, str]]:
	"""(parameter, values) of the boxes asked in the address that this list does not draw: the form sends them again,
	so ticking another box keeps them. Upstream's form does it for the sizes and the colours of an old address."""
	drawn = {item["key"] for item in items}
	options = [key for key in selected if key.startswith(OPTION_PREFIX)]
	asked = {key: selected[key] for key in (*options, "brands", *get_selected({}))}
	return [(key, ",".join(values)) for key, values in asked.items() if values and key not in drawn]
