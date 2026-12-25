# //// Neoffice — added file (no upstream equivalent)
"""What the page of a bundle says of its parts: how many of each, what each costs alone, and what the bundle saves."""

from frappe import _
from frappe.utils import flt

from commera.webshop_catalog.linked_items import read_linked_items
from commera.webshop_catalog.quantities import get_measured_units, name_unit, write_quantity
from commera.webshop_catalog.stock import get_bundle_parts, get_sales_unit_factors


def describe_bundles(product: dict, settings) -> dict[str, dict]:
	"""{size: parts, separately, saving} for the sizes of the page that are bundles."""
	variants = {variant["id"]: variant for variant in product.get("variants") or []}
	bundles = get_bundle_parts(list(variants)) if variants else {}
	if not bundles:
		return {}
	codes = list({code for parts in bundles.values() for code, _qty in parts})
	items, factors = read_linked_items(codes), get_sales_unit_factors(codes)
	units = get_measured_units(codes, in_stock_units=True)
	return {
		bundle: describe_bundle(
			[
				describe_part(code, qty / factors.get(code, 1), items.get(code), settings)
				| {"quantity": write_part_quantity(qty, units.get(code))}
				for code, qty in parts
			],
			variants[bundle].get("price"),
		)
		for bundle, parts in bundles.items()
	}


def write_part_quantity(qty: float, unit: str | None) -> str:
	return f"{write_quantity(qty)} {name_unit(unit, qty) or unit}" if unit else write_quantity(qty)


def describe_part(code: str, sold_units: float, item: dict | None, settings) -> dict:
	"""A price is that of one sales unit: `sold_units` is how many of them the bundle holds."""
	if not item:
		return {"title": code, "detail": "", "url": None, "picture": None, "price": None}
	reference = _("Ref. {0}").format(code) if settings.get("show_reference") else ""
	return {
		"title": item["title"],
		"detail": " · ".join(part for part in (reference, item["variant_title"]) if part),
		"url": item["url"],
		"picture": item["picture"],
		"price": None if item["price"] is None else flt(item["price"] * sold_units, 2),
	}


def describe_bundle(parts: list[dict], price: float | None) -> dict:
	"""The saving is said only when it is real: every part is sold alone here, and together they cost more."""
	prices = [part["price"] for part in parts]
	alone = None if None in prices else flt(sum(prices), 2)
	saving = flt(alone - price, 2) if alone is not None and price is not None else 0
	return {
		"parts": parts,
		"separately": alone if saving > 0 else None,
		"saving": saving if saving > 0 else None,
	}
