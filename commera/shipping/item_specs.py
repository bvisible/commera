import frappe
from frappe.utils import create_batch
from frappe.utils.data import cstr, flt

from commera.shipping.units import LENGTH_IN_CM, WEIGHT_IN_KG  # //// Neoffice
from commera.utils import IN_CLAUSE_CHUNK_SIZE

DEFAULT_PARCEL_DIMENSIONS = {"length": 30.0, "width": 20.0, "height": 10.0}
PACKAGE_FIELDS = {
	"length": "custom_package_length",
	"width": "custom_package_width",
	"height": "custom_package_height",
}
SPEC_FIELDS = ["name", "variant_of", "weight_per_unit", "weight_uom", *PACKAGE_FIELDS.values()]
SPEC_KEYS = ("weight", *PACKAGE_FIELDS)
KG_UOM = "Kg"
# //// Neoffice — the size fields of an Item in our ERPNext fork, the ones its Shipping Rules read.
ERP_SIZE_FIELDS = ["length", "width", "height", "dimensions_uom"]
CENTIMETRE_UOMS = ("Cm", "Centimetre", "Centimeter", "Centimètre")


def has_erp_sizes() -> bool:  # //// Neoffice
	return frappe.get_meta("Item").has_field("length")


def get_shipping_specs(item_codes) -> dict[str, dict]:
	fields = [*SPEC_FIELDS, *(ERP_SIZE_FIELDS if has_erp_sizes() else [])]  # //// Neoffice
	return {
		cstr(row.name): {"variant_of": row.variant_of, **get_specs(row)}
		for chunk in create_batch(list(item_codes), IN_CLAUSE_CHUNK_SIZE)
		for row in frappe.get_all("Item", filters={"name": ["in", chunk]}, fields=fields)  # //// Neoffice
	}


def get_specs(row) -> dict:
	return {
		"weight": get_weight_in_kg(row.weight_per_unit, row.weight_uom),  # //// Neoffice
		**{axis: get_size_in_cm(row, axis) for axis in PACKAGE_FIELDS},  # //// Neoffice
	}


# //// Neoffice — the ERP item's size wins; Commera's own field answers only where the item has none.
def get_size_in_cm(row, axis: str) -> float:
	if flt(row.get(axis)):
		factor = get_unit_factor(LENGTH_IN_CM, row.get("dimensions_uom"), "Cm")
		if factor:
			return flt(flt(row.get(axis)) * factor, 2)
	return flt(row.get(PACKAGE_FIELDS[axis]))


# //// Neoffice — a weight and its unit, not an Item: the line of a delivery has its own (get_delivery_weight).
def get_weight_in_kg(weight: float, unit: str | None) -> float:
	# //// Neoffice — see get_unit_factor.
	factor = get_unit_factor(WEIGHT_IN_KG, unit, "Kg")
	if factor is None:
		return 0.0
	return flt(weight) * factor  # //// Neoffice


# //// Neoffice — a unit the table does not name converts by the ERP's own UOM Conversion Factors.
def get_unit_factor(table: dict, unit: str | None, base: str) -> float | None:
	factor = table.get((unit or base).strip().casefold())
	if factor is not None:
		return factor
	if direct := frappe.db.get_value("UOM Conversion Factor", {"from_uom": unit, "to_uom": base}, "value"):
		return flt(direct)
	reverse = frappe.db.get_value("UOM Conversion Factor", {"from_uom": base, "to_uom": unit}, "value")
	return 1 / flt(reverse) if flt(reverse) else None


def get_shared_specs(specs) -> dict:
	shared = {}
	for key in SPEC_KEYS:
		values = {spec.get(key) for spec in specs}
		if len(values) == 1 and (value := values.pop()):
			shared[key] = value
	return shared


def save_package_specs(item_codes: list, specs: dict) -> None:
	values = {PACKAGE_FIELDS[axis]: flt(specs[axis]) for axis in PACKAGE_FIELDS if axis in specs}
	if "weight" in specs:
		values["weight_per_unit"] = flt(specs["weight"])
		values["weight_uom"] = KG_UOM if frappe.db.exists("UOM", KG_UOM) else None
	if not item_codes or not values:
		return
	# //// Neoffice — upstream wrote these with `db.set_value`, past the Item's own rules, and never on the ERP's
	# //// size fields: a size typed here did not exist for its Shipping Rules. The item is saved, as the desk does.
	sides = [axis for axis in PACKAGE_FIELDS if axis in specs]
	unit = None
	if sides and has_erp_sizes():
		unit = next((uom for uom in CENTIMETRE_UOMS if frappe.db.exists("UOM", uom)), None)  # //// Neoffice
	current = get_shipping_specs(item_codes) if unit else {}
	for item_code in item_codes:
		item = frappe.get_doc("Item", item_code)
		item.update(values)
		if unit:
			size = current[cstr(item_code)]
			item.update({axis: flt(specs.get(axis, size[axis])) for axis in PACKAGE_FIELDS})
			item.dimensions_uom = unit
		item.save(ignore_permissions=True)  # the caller has checked the right to edit the product


def get_parcel_dimensions(specs: list[dict]) -> dict:
	return {
		axis: max((spec.get(axis) or default for spec in specs), default=default)
		for axis, default in DEFAULT_PARCEL_DIMENSIONS.items()
	}
