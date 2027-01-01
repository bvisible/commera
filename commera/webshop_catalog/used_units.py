# //// Neoffice — added file (no upstream equivalent)
"""What a product page says of a used unit: its state, its guarantee, the other units and the new one.
A used unit is its own Item, whose Website Item names the new one in `condition_of_item`."""

import frappe
from frappe import _
from frappe.utils import cint, create_batch, cstr, flt

from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.condition import FIELD, select_used
from commera.webshop_catalog.linked_items import get_codes_to_sell, read_linked_items
from commera.webshop_catalog.sold_units import get_sold_items

CHECKED, DEFECT = "Check Done", "Defect"
# From the best to the worst, as the page lines them up.
GRADES = ("Like New", "Very Good", "Good", "Fair")
MOST_OTHERS = 6


def describe_used_units(product: dict, settings) -> dict[str, dict]:
	"""{size: its state, its guarantee, the new model, the other units} for the sizes that are used."""
	used = {variant["id"]: variant for variant in product.get("variants") or [] if variant.get("condition")}
	if not used:
		return {}
	units, points, sold = read_units(list(used)), read_points(list(used)), get_sold_items(list(used))
	units_by_model = get_units_by_model()
	hidden = bool(product.get("prices_hidden"))
	return {
		code: {
			"grade": get_grade(units[code]),
			"points": get_points(units[code], points.get(code) or []),
			"guarantee": write_guarantee(units[code].warranty_period),
			"sold": code in sold,
			"unique": is_unique(variant, settings),
			"new": get_new_model(units[code].condition_of_item, hidden),
			"others": get_other_units(code, units_by_model.get(units[code].condition_of_item, []), hidden),
		}
		for code, variant in used.items()
		if code in units
	}


def is_unique(variant: dict, settings) -> bool:
	"""The last piece of it: the page then says "one of a kind" in place of its stock."""
	return settings.get("stock_display") != "nothing" and flt(variant.get("quantity_available")) == 1


# The state of a unit


def read_units(item_codes: list[str]) -> dict[str, frappe._dict]:
	"""What its sheet says of each, and the guarantee the ERP keeps on the Item."""
	said = shop_sheet.read_sizes(item_codes, shop_sheet.CONDITION_FIELDS)
	rows = frappe.get_all("Item", filters={"name": ("in", item_codes)}, fields=["name", "warranty_period"])
	return {row.name: frappe._dict(said.get(row.name, {}), **row) for row in rows}


def read_points(item_codes: list[str]) -> dict[str, list]:
	"""What the merchant wrote of each unit, line by line, a defect with its photo."""
	sheets = shop_sheet.read_rows(item_codes)
	rows = shop_sheet.read_table([sheet.name for sheet in sheets.values()], shop_sheet.CONDITION_POINTS)
	return {code: rows[sheet.name] for code, sheet in sheets.items() if sheet.name in rows}


def get_grade(unit: frappe._dict) -> str:
	return unit.condition_grade if unit.condition_grade in GRADES else ""


def get_grades() -> dict[str, str]:
	"""Jinja: the four grades in the words of the shop, from the best to the worst."""
	names = (
		_("Like New", context="Condition of a used unit"),
		_("Very Good", context="Condition of a used unit"),
		_("Good", context="Condition of a used unit"),
		_("Fair", context="Condition of a used unit"),
	)
	return dict(zip(GRADES, names, strict=True))


def get_points(unit: frappe._dict, rows: list) -> list[dict]:
	"""What was checked, then the defects; the free text of the former webshop is read as defects, one per line."""
	points = [
		{"checked": row.kind == CHECKED, "text": cstr(row.text).strip(), "image": row.image or None}
		for row in rows
		if cstr(row.text).strip()
	]
	points += [
		{"checked": False, "text": line.strip(), "image": None}
		for line in cstr(unit.condition_details).splitlines()
		if line.strip()
	]
	return sorted(points, key=lambda point: not point["checked"])


def write_guarantee(days) -> str:
	days = cint(days)
	if days <= 0:
		return ""
	months = round(days / 30) if days < 365 else round(days / 365 * 12)
	if days < 28:
		return _("Guarantee {0} days").format(days)
	return _("Guarantee 1 month") if months <= 1 else _("Guarantee {0} months").format(months)


def add_defect_photos(product: dict, used: dict[str, dict]) -> dict:
	"""The product with the photo of each defect in its gallery, once; each point then knows the rank of its own."""
	images, alts = list(product.get("images") or []), list(product.get("image_alts") or [])
	for unit in used.values():
		for point in unit["points"]:
			if not point["image"]:
				point["photo"] = None
				continue
			if point["image"] not in images:
				alts = [*alts, *[""] * (len(images) - len(alts)), point["text"]]
				images.append(point["image"])
			point["photo"] = images.index(point["image"])
	return {**product, "images": images, "image_alts": alts}


# The new model and the other units


def get_units_by_model() -> dict[str, list[str]]:
	"""{new item: its used units}. They are few: read together, once, until an Item changes."""
	from commera.storefront.cache import get_epoch_cached

	return get_epoch_cached("used_units_by_model", (), ("catalog",), read_units_by_model, ttl=300)


def read_units_by_model() -> dict[str, list[str]]:
	if not (shop_sheet.has_field(FIELD) and shop_sheet.has_field("condition_of_item")):
		return {}
	models = {code: model for code, model in select_used("condition_of_item").run() if model}
	units = {}
	for chunk in create_batch(list(models), IN_CLAUSE_CHUNK_SIZE):
		for code in frappe.get_all("Item", filters={"name": ("in", chunk), "disabled": 0}, pluck="name"):
			units.setdefault(models[code], []).append(code)
	return {model: sorted(codes) for model, codes in units.items()}


def get_other_units(item_code: str, units: list[str], prices_hidden: bool) -> list[dict]:
	"""The best state first, then the cheapest; a unit of an unknown state comes last."""
	others = get_units_for_sale([unit for unit in units if unit != item_code], prices_hidden)
	ranks = {grade: rank for rank, grade in enumerate(GRADES)}
	return sorted(others, key=lambda unit: ranks.get(unit["grade"], len(GRADES)))[:MOST_OTHERS]


def get_units_for_sale(item_codes: list[str], prices_hidden: bool) -> list[dict]:
	"""Those a buyer of this shop can order now, the cheapest first."""
	units = [
		{**item, "code": code}
		for code, item in read_linked_items(item_codes).items()
		if item["url"] and item["available"] and (prices_hidden or item["price"])
	]
	if not units:
		return []
	codes = [unit["code"] for unit in units]
	states, points = read_units(codes), read_points(codes)
	for unit in units:
		state = states[unit["code"]]
		said = get_points(state, points.get(unit["code"]) or [])
		unit["grade"] = get_grade(state)
		unit["note"] = said[0]["text"] if said else ""
	return sorted(units, key=lambda unit: (flt(unit["price"]), unit["code"]))


def get_new_model(item_code: str | None, prices_hidden: bool) -> dict | None:
	"""The new product, when this shop sells it on a page of its own; of a template, its cheapest variant."""
	if not item_code or not frappe.db.exists("Item", item_code):
		return None
	models = [
		model
		for model in read_linked_items(get_codes_to_sell(item_code)).values()
		if model["url"] and (prices_hidden or model["price"])
	]
	return min(models, key=lambda model: (not model["available"], flt(model["price"])), default=None)


def get_used_offers(product: dict, settings) -> dict[str, dict]:
	"""{new size: the cheapest used unit of it}, for the line "Also second-hand from"."""
	if not settings.get("show_used_units"):
		return {}
	units_by_model, offers = get_units_by_model(), {}
	if not units_by_model:
		return {}
	hidden = bool(product.get("prices_hidden"))
	for variant in product.get("variants") or []:
		if variant.get("condition"):
			continue
		template = frappe.get_cached_value("Item", variant["id"], "variant_of")
		units = units_by_model.get(variant["id"]) or units_by_model.get(template)
		if units and (for_sale := get_units_for_sale(units, hidden)):
			offers[variant["id"]] = {"url": for_sale[0]["url"], "price": for_sale[0]["price"]}
	return offers
