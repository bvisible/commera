# //// Neoffice — added file (no upstream equivalent)
"""What Google shows of a product: the title, the text and the address of each of its pages, and what its Shopping feed takes
from the product. Written where the shop reads it, and on the Website Item the product follows."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, get_url
from frappe.website.utils import cleanup_page_name

from commera import merchant_feed_rules as rules
from commera import old_addresses
from commera.catalog.completeness import get_points
from commera.discovery.seo import get_gtins, get_store_name, is_gtin
from commera.webshop_catalog import website_items
from commera.webshop_catalog.condition import get_conditions

PAGE = "Style Attribute Variant"
# The two texts of a page, and where its Website Item holds them.
TEXTS = {"meta_title": "seo_title", "meta_description": "seo_description"}
MAX_CATEGORIES = 200


def read_google(item_template: str, item_group: str | None, pages: list, item_codes: list) -> dict:
	"""`pages` and `item_codes` in the order the screen shows them."""
	barcodes, settings = get_gtins(item_codes), rules.get_settings()
	return {
		"google_pages": read_pages(pages),
		"barcodes": [{"item_code": code, "barcode": barcodes.get(code, "")} for code in item_codes],
		"site": {"name": get_store_name(), "address": get_url()},
		"feed": {
			"is_on": settings["on"],
			"leaves_category_out": item_group in rules.get_excluded_groups(),
			"leaves_used_out": bool(item_codes)
			and not settings["second_hand"]
			and len(get_conditions(item_codes)) == len(item_codes),
			"category": rules.get_category(item_group),
			"known_categories": get_known_categories(),
		},
		"missing": [row["point"] for row in get_points([item_template]).get(item_template, [])],
	}


def read_pages(names: list) -> list[dict]:
	if not names:
		return []
	fields = ["name", "attribute_value", "display_name", "route", "noindex", *TEXTS]
	rows = {row.name: row for row in frappe.get_all(PAGE, filters={"name": ["in", names]}, fields=fields)}
	return [
		{
			"name": name,
			"option": rows[name].attribute_value or "",
			"shown_title": rows[name].display_name or "",
			"title": rows[name].meta_title or "",
			"description": rows[name].meta_description or "",
			"route": rows[name].route or "",
			"hidden": bool(rows[name].noindex),
		}
		for name in names
		if name in rows
	]


def get_known_categories() -> list[str]:
	"""Google's categories the shop already uses, to pick from: the ones its own categories have."""
	if not rules.has_field("Item Group", rules.CATEGORY):
		return []
	return frappe.get_all(
		"Item Group",
		filters={rules.CATEGORY: ["is", "set"]},
		pluck=rules.CATEGORY,
		distinct=True,
		order_by=f"{rules.CATEGORY} asc",
		limit=MAX_CATEGORIES,
	)


def write_pages(item, rows, copy):
	"""The Website Item holds one text for every page: it takes theirs when they agree, and none when each has its own."""
	own = set(frappe.get_all(PAGE, filters={"item_style": item.name}, pluck="name"))
	wanted = {}
	for row in rows:
		if row.get("name") not in own:
			frappe.throw(_("This page is not one of the product's."), frappe.DoesNotExistError)
		wanted[row["name"]] = {
			"meta_title": cstr(row.get("title")).strip(),
			"meta_description": cstr(row.get("description")).strip(),
			"noindex": cint(bool(row.get("hidden"))),
			"route": read_address(row["name"], row.get("route")),
		}

	def save():
		for name, values in wanted.items():
			page = frappe.get_doc(PAGE, name)
			former = page.route
			if all(cstr(page.get(field)) == cstr(value) for field, value in values.items()):
				continue
			page.update(values)
			page.save()
			if former and page.route != former:
				website_items.write_route(item.name, former, page.route)
		texts = frappe.get_all(PAGE, filters={"item_style": item.name}, fields=list(TEXTS))
		for field, target in TEXTS.items():
			said = {cstr(row[field]) for row in texts}
			copy.values[target] = said.pop() if len(said) == 1 else ""

	return save


def read_address(page: str, value) -> str:
	"""The last part of the page's address, as the shop writes one; refused when another page answers there."""
	typed = cstr(value).strip().strip("/").removeprefix(old_addresses.PRODUCT_PREFIX)
	# The screen sends every address back: one nobody touched stays, the old shop's « category/product » too.
	if typed and typed == cstr(frappe.db.get_value(PAGE, page, "route")).strip("/"):
		return typed
	route = cleanup_page_name(typed).replace("_", "-").strip("-") if typed else ""
	if not route:
		frappe.throw(_("Give the page an address."))
	if taken := frappe.db.get_value(PAGE, {"route": route, "name": ["!=", page]}, "display_name"):
		frappe.throw(_("{0} already has this address. Choose another one.").format(taken))
	return route


def write_barcodes(item, rows, copy):
	"""One valid barcode for each thing sold; the codes of another kind an item has are left alone."""
	sold = {item.name, *frappe.get_all("Item", filters={"variant_of": item.name}, pluck="name")}
	wanted = {cstr(row.get("item_code")): cstr(row.get("barcode")).strip() for row in rows}
	if set(wanted) - sold:
		frappe.throw(_("This variant is not one of the product's."), frappe.DoesNotExistError)
	for barcode in wanted.values():
		if barcode and not is_gtin(barcode):
			frappe.throw(
				_(
					"{0} is not a barcode: it has 8, 12, 13 or 14 digits, the last one checks the others."
				).format(barcode)
			)
	if item.name in wanted:
		set_barcode(item, wanted.pop(item.name))

	def save():
		for code, barcode in wanted.items():
			size = frappe.get_doc("Item", code)
			if set_barcode(size, barcode):
				# As in product_sheet.write_sizes: the caller announces the change.
				size.flags.commera_announced_by_caller = True
				size.save()

	return save


def set_barcode(item, barcode: str) -> bool:
	"""Put `barcode` in the place of the item's first valid one; False when nothing changes."""
	row = next((row for row in item.get("barcodes") or [] if is_gtin(cstr(row.barcode).strip())), None)
	if cstr(row.barcode if row else "").strip() == barcode:
		return False
	kind = {13: "EAN", 8: "EAN-8", 12: "UPC-A"}.get(len(barcode), "")
	if row and barcode:
		row.barcode, row.barcode_type = barcode, kind
	elif row:
		item.remove(row)
	else:
		item.append("barcodes", {"barcode": barcode, "barcode_type": kind})
	return True
