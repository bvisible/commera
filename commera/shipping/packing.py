# //// Neoffice — added file (no upstream equivalent)
"""The parcel a cart or a delivery packs into, as our ERPNext fork measures it for its Shipping Rules."""

import frappe
from erpnext.accounts.doctype.shipping_rule.shipping_rule import ShippingRule
from frappe.utils.data import cint, cstr, flt

from commera.shipping.item_specs import get_unit_factor
from commera.shipping.units import LENGTH_IN_CM

AXES = ("length", "width", "height")


def get_packed_dimensions(document, specs: dict) -> dict:
	"""Empty on upstream ERPNext, or when a line has no size: the caller keeps its own parcel."""
	packer = getattr(ShippingRule, "calculate_optimal_packing", None)
	if not packer:
		return {}
	erp_sizes = get_erp_sizes({cstr(row.item_code) for row in document.items})
	units = []
	for row in document.items:
		size = erp_sizes.get(cstr(row.item_code)) or specs.get(cstr(row.item_code)) or {}
		if not all(size.get(axis) for axis in AXES):
			return {}
		units += [{axis: size[axis] for axis in AXES}] * max(cint(abs(flt(row.qty))), 1)
	packed = packer(units)
	return {axis: flt(packed[axis], 2) for axis in AXES if packed.get(axis)}


def get_erp_sizes(item_codes: set) -> dict[str, dict]:
	"""The sizes of the ERP item in cm: the ones its Shipping Rules read."""
	if not item_codes or not frappe.get_meta("Item").has_field("length"):
		return {}
	sizes = {}
	for item in frappe.get_all(
		"Item", filters={"name": ["in", list(item_codes)]}, fields=["name", *AXES, "dimensions_uom"]
	):
		factor = get_unit_factor(LENGTH_IN_CM, item.dimensions_uom, "Cm")
		if factor and all(flt(item.get(axis)) for axis in AXES):
			sizes[cstr(item.name)] = {axis: flt(flt(item.get(axis)) * factor, 2) for axis in AXES}
	return sizes
