# //// Neoffice — added file (no upstream equivalent)
"""A used unit put on sale from the page of the new product: an item of its own, one piece of it, whose Website Item names
the new one in `condition_of_item` (webshop_catalog/used_units.py shows it). Its texts, brand, measures and taxes are the new one's."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt

from commera import shop_catalogue, stock_receipt
from commera.catalog.media import parse_image_urls
from commera.catalog.option_rules import DEFAULT_OPTION_VALUE, DEFAULT_SIZE_VALUE
from commera.catalog.options import get_variant_values
from commera.catalog.product_media import read_photos
from commera.catalog.product_sheet import (
	check_rows,
	get_pages,
	read_specification_rows,
	read_specifications,
	save_sheet,
)
from commera.catalog.products import save_product, save_product_published
from commera.webshop_catalog import content, shop_sheet
from commera.webshop_catalog.condition import FIELD, get_conditions, is_kept_on_the_item_too
from commera.webshop_catalog.stock import get_receiving_warehouse
from commera.webshop_catalog.used_units import DEFECT, GRADES

PAGE = "Style Attribute Variant"
USED = "Second-hand"
MAX_DEFECTS = 20
MAX_CONTENTS = 30
MAX_MONTHS = 120
# What the used unit takes from the new one, besides what its page says.
COPIED_FIELDS = (
	"weight_per_unit",
	"weight_uom",
	"length",
	"width",
	"height",
	"dimensions_uom",
	"gst_hsn_code",
	"customs_tariff_number",
	"country_of_origin",
)


def sell_used_unit(
	item_code: str,
	grade: str,
	price,
	cost,
	defects=None,
	guarantee_months=0,
	serial_no: str | None = None,
	contents=None,
) -> dict:
	"""`item_code`: the new item it is a copy of, a variant when the product has some."""
	new = get_new_item(item_code)
	if grade not in GRADES:
		frappe.throw(_("Choose the state of this unit."))
	if flt(price) <= 0:
		frappe.throw(_("Enter a price above zero."))
	if flt(cost) <= 0:
		frappe.throw(_("Enter what this unit cost you: stock cannot come in at zero."))
	points = read_defects(defects)
	refuse_taken_serial(serial_no)
	template = frappe.get_doc("Item", new.variant_of) if new.variant_of else new

	code = get_free_code(new.name)
	save_product(
		get_title(new, template),
		template.item_group,
		price=price,
		item_code=code,
		description=content.get_long_description(template.name),
		is_stock_item=1,
		stock_uom=new.stock_uom,
	)
	describe(code, new, template, grade, points, guarantee_months, serial_no)
	save_sheet(
		code,
		{
			"short_description": shop_sheet.read_products([template.name], [shop_sheet.SHORT_TEXT])[
				template.name
			][shop_sheet.SHORT_TEXT],
			"specifications": get_specifications(template, contents),
			"brand": template.brand or "",
			"condition": USED,
		},
	)
	take_cover_photo(code, new, template)
	sell_where_the_new_one_is(code, template.name)
	stock_receipt.receive(
		{code: 1}, {code: flt(cost)}, get_receiving_warehouse(), serials={code: cstr(serial_no).strip()}
	)
	published, _went_live = save_product_published(code, 1)
	route = frappe.db.get_value(PAGE, {"item_style": code}, "route")
	return {
		"name": code,
		"is_published": bool(published["updated"]),
		"blockers": sorted({reason for row in published["skipped"] for reason in row["blockers"]}),
		"storefront_url": f"/products/{route}" if route else None,
	}


def get_new_item(item_code: str):
	new = frappe.get_doc("Item", item_code)
	new.check_permission("read")
	# Without the field, a used unit would go on sale as a new one.
	if not shop_sheet.has_field(FIELD):
		frappe.throw(_("Unknown field: {0}").format(FIELD))
	if new.has_variants:
		frappe.throw(_("Choose which variant this used unit is."))
	if get_conditions([new.name]):
		frappe.throw(_("{0} is a used unit itself: start from the new product.").format(new.item_name))
	return new


def refuse_taken_serial(serial_no: str | None) -> None:
	"""Said with the product that holds it: the stock names the item being made, which the seller never saw."""
	serial_no = cstr(serial_no).strip()
	if serial_no and not stock_receipt.takes_serial_numbers():
		frappe.throw(
			_("Serial numbers are switched off in the stock settings. Leave the serial number empty.")
		)
	if held_by := serial_no and frappe.db.get_value("Serial No", serial_no, "item_code"):
		title = frappe.get_cached_value("Item", held_by, "item_name")
		frappe.throw(
			_("Serial number {0} already belongs to {1}. Enter another one, or leave it empty.").format(
				serial_no, title
			)
		)


def get_free_code(new_code: str) -> str:
	"""MCE-20-O1, then O2: the reference tells which product it is a unit of."""
	stem = f"{new_code[:130]}-O"
	taken = set(frappe.get_all("Item", filters={"name": ["like", f"{stem}%"]}, pluck="name"))
	return next(f"{stem}{rank}" for rank in range(1, len(taken) + 2) if f"{stem}{rank}" not in taken)


def get_title(new, template) -> str:
	hidden = (DEFAULT_OPTION_VALUE, DEFAULT_SIZE_VALUE)
	values = [
		value for value in get_variant_values([new.name]).get(new.name, {}).values() if value not in hidden
	]
	return f"{template.item_name} ({', '.join(values)})" if values else template.item_name


def read_defects(rows) -> list[dict]:
	points = []
	for row in check_rows(rows or [], MAX_DEFECTS):
		text, image = " ".join(cstr(row.get("text")).split()), cstr(row.get("image")).strip()
		if not text and not image:
			continue
		if not text:
			frappe.throw(_("Say in a few words what the photo of the defect shows."))
		points.append({"kind": DEFECT, "text": text, "image": image or None})
	if images := [point["image"] for point in points if point["image"]]:
		parse_image_urls(images)
	return points


def get_specifications(template, contents) -> list[dict]:
	"""Those of the new product, then what comes with this unit."""
	inside = [" ".join(cstr(thing).split()) for thing in check_rows(contents or [], MAX_CONTENTS)]
	rows = read_specifications(template.name)
	if any(inside):
		rows.append({"label": _("In the box"), "value": ", ".join(thing for thing in inside if thing)})
	return rows


def describe(code: str, new, template, grade: str, points: list, guarantee_months, serial_no) -> None:
	item = frappe.get_doc("Item", code)
	item.update({field: new.get(field) for field in COPIED_FIELDS if item.meta.has_field(field)})
	state = {FIELD: USED, "condition_grade": grade, "condition_of_item": new.name}
	if is_kept_on_the_item_too():
		item.update(state)
	# One item of the ERP copied from another: its documents say the same. A variant's own is but its name.
	item.description = template.description
	months = min(max(cint(guarantee_months), 0), MAX_MONTHS)
	item.warranty_period = cstr(round(months * 365 / 12)) if months else ""
	if cstr(serial_no).strip():
		item.has_serial_no = 1
	if taxes := new.get("taxes") or template.get("taxes"):
		fields = ("item_tax_template", "tax_category", "valid_from", "minimum_net_rate", "maximum_net_rate")
		item.set("taxes", [{field: row.get(field) for field in fields} for row in taxes])
	item.save()
	# With their layout: save_sheet keeps the HTML of a value that reads the same.
	specifications = [
		{"label": row.label, "description": row.description} for row in read_specification_rows(template.name)
	]
	tables = {shop_sheet.CONDITION_POINTS: points, shop_sheet.SPECIFICATIONS: specifications}
	shop_sheet.write_product(code, {}, tables, for_all=state)


def take_cover_photo(code: str, new, template) -> None:
	"""The new product's first photo, so that the unit has a picture; those of its defects follow it on its page."""
	pages = frappe.get_all(
		"Color Size Item", filters={"item_code": new.name, "parenttype": PAGE}, pluck="parent", limit=1
	)
	photos = [
		photo
		for found in read_photos(pages or get_pages(template.name)).values()
		for photo in found["photos"]
	]
	if not photos:
		return
	for name in get_pages(code):
		page = frappe.get_doc(PAGE, name)
		page.add_images([photos[0]["image"]])
		if photos[0]["description"] and page.images[0].meta.has_field("image_alt"):
			page.images[0].image_alt = photos[0]["description"]
			page.save()


def sell_where_the_new_one_is(code: str, template: str) -> None:
	shops = shop_catalogue.get_shops()
	if len(shops) < 2:
		return
	if sold_in := shop_catalogue.get_sold_in([template], shops)[template]:
		shop_catalogue.write_shops({code: sold_in})
