# //// Neoffice — added file (no upstream equivalent)
"""M0 of the webshop migration: a read-only report of what a site's webshop holds and what blocks a product.
Run it with `bench --site <site> execute commera.webshop_catalog.preflight.print_report`; it writes nothing."""

import frappe
from frappe.utils import cstr, flt, now

from commera import doctype_owner
from commera.catalog.base_prices import get_public_rates
from commera.catalog.option_rules import MAX_PRODUCT_OPTIONS
from commera.importers.erpnext_items import get_kind, get_option_attribute
from commera.platform.db import get_rows
from commera.webshop_catalog import former_shop, shop_listing

WEBSHOP_ITEM = "Website Item"
NEW_CONDITIONS = frozenset({"", "new", "neuf"})
USED_CONDITIONS = frozenset({"second-hand", "refurbished"})

BLOCKERS = {
	"no_public_price": "a size has no public price above zero",
	"manufacturer_variants": "its variants are based on manufacturers, which a page cannot show as options",
	"too_many_attributes": f"more than {MAX_PRODUCT_OPTIONS} attributes, the extra ones are folded into a label",
	"not_for_sale": "an item is disabled or not for sale",
	"not_new": "an item has a condition the shop cannot show",
	"no_variants": "a template with no published variant",
}
WARNINGS = {
	"bundle": "a product bundle: its stock follows its components",
	"other_warehouse": "a warehouse other than the shop's",
	"group_warehouse": "a group warehouse: its children must be summed",
	"unpublished_variants": "enabled variants not published: they would become sellable sizes",
	"some_shops": "sold in some shops only: the others will not list it",  # //// Neoffice
}

# Contents the webshop holds that Commera has no place for: (key, Website Item field, "rows" or "value").
CONTENTS = (
	("videos", "videos", "rows"),
	("tabs", "tabs", "rows"),
	("offers", "offers", "rows"),
	("extra_groups", "website_item_groups", "rows"),
	("recommended", "recommended_items", "rows"),
	("ranking", "ranking", "value"),
	("short_description", "short_description", "value"),
	("long_description", "web_long_description", "value"),
	("page_content", "website_content", "value"),
	("image_alt", "website_image_alt", "value"),
	("image_focus", "image_focus", "value"),
	("slideshow", "slideshow", "value"),
	("backorder", "on_backorder", "value"),
	("video_link", "neoffice_video_url", "value"),
)
OPTIONAL_FIELDS = ("sold", "item_condition", "website_warehouse")
# A value the webshop writes on every item by default is not content.
DEFAULT_VALUES = {"image_focus": "center"}


def is_webshop_installed() -> bool:
	"""Whether the shop's Website Items can be read and written here: the type loads and its table is there."""
	return doctype_owner.is_doctype_loadable(WEBSHOP_ITEM) and frappe.db.table_exists(WEBSHOP_ITEM)


def get_empty_report() -> dict:
	return {
		"site": frappe.local.site,
		"generated_on": cstr(now()),
		"webshop_installed": False,
		"published_items": 0,
		"products": {"total": 0, "with_variants": 0, "simple": 0, "sizes": 0, "pages": 0},
		"groups": [],
		"blockers": {},
		"warnings": {},
		"contents": {},
		"blocked_products": 0,
		"ready_products": 0,
		"payment_methods_not_carried": [],
		"payment_keys_to_enter": [],
		"sold_offline": [],
	}


def get_dropped_payment_methods() -> list[str]:
	"""The old shop's ways to pay that Commera has no equivalent of: to replace before the switch."""
	from commera.webshop_catalog import payment_methods

	return payment_methods.get_unmatched()


def get_payment_keys_to_enter() -> list[str]:
	"""The ways to pay that come over without their keys: the merchant types them in Commera."""
	from commera.webshop_catalog import payment_methods

	return payment_methods.get_keys_to_enter()


def get_sold_offline() -> list[str]:
	"""The websites the takeover would open closed (closure.get_shops_sold_offline)."""
	from commera.closure import get_shops_sold_offline

	return [row["title"] for row in get_shops_sold_offline()]


def get_preflight_report() -> dict:
	"""Everything M0 reports, as data. Reads only."""
	report = get_empty_report()
	if not is_webshop_installed():
		return report

	report["webshop_installed"] = True
	report["payment_methods_not_carried"] = get_dropped_payment_methods()
	report["payment_keys_to_enter"] = get_payment_keys_to_enter()
	report["sold_offline"] = get_sold_offline()
	website_items = get_published_website_items()
	report["published_items"] = len(website_items)
	if not website_items:
		return report

	groups, sizes = get_checked_groups(website_items)
	for group in groups:
		add_to_codes(report["blockers"], group, "blockers", BLOCKERS)
		add_to_codes(report["warnings"], group, "warnings", WARNINGS)
	blocked = [group for group in groups if group["blockers"]]
	report["groups"] = [
		{key: value for key, value in group.items() if key != "website_rows"} for group in groups
	]
	report["blocked_products"] = len(blocked)
	report["ready_products"] = len(groups) - len(blocked)
	report["products"] = {
		"total": len(groups),
		"with_variants": sum(1 for group in groups if group["kind"] == "template"),
		"simple": sum(1 for group in groups if group["kind"] == "simple"),
		"sizes": len(sizes),
		"pages": sum(group["pages"] for group in groups),
	}
	report["contents"] = get_contents(website_items)
	return report


def get_published_website_items() -> list:
	meta = frappe.get_meta(WEBSHOP_ITEM)
	fields = ["name", "item_code", "published"] + [
		fieldname
		for fieldname in OPTIONAL_FIELDS
		+ tuple(fieldname for _key, fieldname, kind in CONTENTS if kind == "value")
		if meta.has_field(fieldname)
	]
	rows = frappe.get_all(
		WEBSHOP_ITEM, filters={"published": 1}, fields=list(dict.fromkeys(fields)), limit_page_length=0
	)
	return [row for row in rows if not row.get("sold") and row.item_code]


def get_item_facts(website_items: list) -> dict:
	"""Item facts by item code for the published items, their templates and the variants of those."""
	fields = [
		"name",
		"item_name",
		"variant_of",
		"has_variants",
		"variant_based_on",
		"disabled",
		"is_sales_item",
	]
	if frappe.get_meta("Item").has_field("item_condition"):
		fields.append("item_condition")
	items = {}

	def read(codes):
		codes = [code for code in dict.fromkeys(codes) if code and code not in items]
		for code, (row,) in get_rows("Item", "name", codes, fields).items():
			items[code] = row

	read([row.item_code for row in website_items])
	read([row.variant_of for row in items.values() if row.variant_of])
	templates = [row.name for row in items.values() if row.has_variants]
	for variants in get_rows("Item", "variant_of", templates, fields).values():
		for variant in variants:
			items.setdefault(variant.name, variant)
	return items


def get_checked_groups(website_items: list, with_warnings: bool = True) -> tuple[list, list]:
	"""The products of the published items with their blockers, warnings and page count, and their sizes. The warnings cost
	several reads a product: a takeover, or its window, asks for the blockers alone."""
	items = get_item_facts(website_items)
	groups = get_groups(website_items, items)
	templates = [group["product"] for group in groups if group["kind"] == "template"]
	attributes = get_rows(
		"Item Variant Attribute", "parent", templates, ["attribute"], filters={"parenttype": "Item"}
	)
	sizes = sorted({code for group in groups for code in group["item_codes"]})
	rates, card = get_rates(sizes), former_shop.get_card_to_sell()
	values = get_rows(
		"Item Variant Attribute",
		"parent",
		sizes,
		["attribute", "attribute_value"],
		filters={"parenttype": "Item"},
	)
	warehouses = get_warehouse_facts()

	for group in groups:
		group["attributes"] = [row.attribute for row in attributes.get(group["product"], [])]
		group["blockers"] = get_blockers(group, items, rates, card)
		group["warnings"] = get_warnings(group, items, warehouses) if with_warnings else {}
		group["pages"] = 0 if group["blockers"] else get_page_count(group, values)
	return groups, sizes


def get_groups(website_items: list, items: dict) -> list:
	"""One entry per product, a template or a simple item: its published rows and the sizes it would sell."""
	groups = {}
	for website_item in website_items:
		item = items.get(website_item.item_code)
		if not item:
			continue
		product = item.variant_of or item.name
		root = items.get(product) or item
		group = groups.setdefault(
			product,
			{
				"product": product,
				"item_name": root.item_name,
				"kind": "template" if root.has_variants else "simple",
				"website_rows": [],
				"item_codes": [],
			},
		)
		group["website_rows"].append(website_item)
		if not item.has_variants and item.name not in group["item_codes"]:
			group["item_codes"].append(item.name)
	for group in groups.values():
		group["item_codes"].sort()
	return sorted(groups.values(), key=lambda group: group["product"])


def get_rates(item_codes: list) -> dict:
	"""The best public rate of each item in the lists the webshop or Commera sells from."""
	lists = {
		cstr(frappe.db.get_single_value("Commera Settings", "sale_price_list")),
		cstr(frappe.db.get_single_value("Commera Settings", "default_price_list")),
	}
	if frappe.db.exists("DocType", "Webshop Settings"):
		meta = frappe.get_meta("Webshop Settings")
		lists.update(
			cstr(frappe.db.get_single_value("Webshop Settings", fieldname))
			for fieldname in ("price_list", "compare_at_price_list")
			if meta.has_field(fieldname)
		)
	rates = {}
	for row in get_public_rates(item_codes, sorted(name for name in lists if name)):
		rates[row.item_code] = max(rates.get(row.item_code, 0), flt(row.rate))
	return rates


def get_warehouse_facts() -> dict:
	"""The shop's warehouse and which warehouses are groups."""
	return {
		"shop": cstr(frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")),
		"groups": set(frappe.get_all("Warehouse", filters={"is_group": 1}, pluck="name")),
	}


def get_blockers(group: dict, items: dict, rates: dict, card: str | None = None) -> dict:
	"""Blocker code to the items that trigger it, for one product. Empty when nothing blocks it. `card` is the gift card: its
	buyer chooses the amount, it needs no price."""
	root = items.get(group["product"])
	sizes = group["item_codes"]
	checked = list(dict.fromkeys([group["product"], *sizes]))
	blockers = {}

	if group["kind"] == "template" and not sizes:
		blockers["no_variants"] = {"item_codes": [group["product"]], "detail": None}
	if unpriced := [code for code in sizes if rates.get(code, 0) <= 0 and code != card]:
		blockers["no_public_price"] = {"item_codes": unpriced, "detail": None}
	if root and root.variant_based_on == "Manufacturer":
		blockers["manufacturer_variants"] = {"item_codes": [root.name], "detail": None}
	if group["kind"] == "template" and len(group["attributes"]) > MAX_PRODUCT_OPTIONS:
		blockers["too_many_attributes"] = {
			"item_codes": [group["product"]],
			"detail": len(group["attributes"]),
		}
	if unsellable := [
		code for code in checked if code in items and (items[code].disabled or not items[code].is_sales_item)
	]:
		blockers["not_for_sale"] = {"item_codes": unsellable, "detail": None}
	if not_new := get_not_new(group, items, checked):
		blockers["not_new"] = {"item_codes": not_new, "detail": None}
	return blockers


def get_not_new(group: dict, items: dict, checked: list) -> list:
	"""Items whose condition is none of new, second-hand or refurbished, by the Website Item (what the shop
	showed) or by the Item itself."""
	website_condition = {
		row.item_code: cstr(row.get("item_condition"))
		for row in group["website_rows"]
		if row.get("item_condition")
	}
	# A second-hand or refurbished unit becomes a page: its condition is shown and offered (occasions.py).
	known = NEW_CONDITIONS | USED_CONDITIONS
	not_new = []
	for code in checked:
		conditions = [
			website_condition.get(code, ""),
			cstr(items[code].get("item_condition")) if code in items else "",
		]
		if any(condition.strip().lower() not in known for condition in conditions):
			not_new.append(code)
	return not_new


def get_warnings(group: dict, items: dict, warehouses: dict) -> dict:
	"""What does not block a product but changes how it behaves once it is a Commera page."""
	warnings = {}
	# //// Neoffice — several shops: a product its Website Items reserve for some shops.
	if frappe.db.exists("DocType", shop_listing.SITES, cache=True):
		if shops := shop_listing.get_listed_shops(group["product"]):
			warnings["some_shops"] = {"item_codes": [group["product"]], "detail": ", ".join(shops)}
	codes = list(dict.fromkeys([group["product"], *group["item_codes"]]))
	if frappe.db.exists("DocType", "Product Bundle") and (
		bundles := frappe.get_all(
			"Product Bundle", filters={"new_item_code": ["in", codes]}, pluck="new_item_code"
		)
	):
		warnings["bundle"] = {"item_codes": sorted(bundles), "detail": None}

	used = {
		row.item_code: cstr(row.get("website_warehouse"))
		for row in group["website_rows"]
		if row.get("website_warehouse")
	}
	if elsewhere := sorted(
		code for code, warehouse in used.items() if warehouses["shop"] and warehouse != warehouses["shop"]
	):
		warnings["other_warehouse"] = {"item_codes": elsewhere, "detail": None}
	if grouped := sorted(code for code, warehouse in used.items() if warehouse in warehouses["groups"]):
		warnings["group_warehouse"] = {"item_codes": grouped, "detail": None}

	if group["kind"] == "template":
		hidden = sorted(
			code
			for code, item in items.items()
			if item.variant_of == group["product"] and not item.disabled and code not in group["item_codes"]
		)
		if hidden:
			warnings["unpublished_variants"] = {"item_codes": hidden, "detail": None}
	return warnings


def add_to_codes(bucket: dict, group: dict, key: str, labels: dict):
	for code, found in group[key].items():
		entry = bucket.setdefault(code, {"label": labels[code], "products": []})
		entry["products"].append(
			{
				"product": group["product"],
				"item_name": group["item_name"],
				"item_codes": found["item_codes"],
				"detail": found["detail"],
			}
		)


def get_page_count(group: dict, values: dict) -> int:
	"""Colour pages the product would have: one per value of its page axis among the sizes it sells."""
	if group["kind"] == "simple" or not group["item_codes"]:
		return 1 if group["item_codes"] else 0
	kind = get_kind(True, group["attributes"])
	option_attribute = get_option_attribute(kind, group["attributes"])
	options = {
		row.attribute_value
		for code in group["item_codes"]
		for row in values.get(code, [])
		if row.attribute == option_attribute and row.attribute_value
	}
	return len(options) or 1


def get_contents(website_items: list) -> dict:
	"""How many published items carry each content Commera has no place for."""
	meta = frappe.get_meta(WEBSHOP_ITEM)
	names = [row.name for row in website_items]
	contents = {}
	for key, fieldname, kind in CONTENTS:
		if not meta.has_field(fieldname):
			continue
		if kind == "value":
			default = DEFAULT_VALUES.get(fieldname)
			contents[key] = sum(
				1
				for row in website_items
				if row.get(fieldname) and cstr(row.get(fieldname)).lower() != default
			)
		else:
			child = meta.get_field(fieldname).options
			contents[key] = len(
				set(get_rows(child, "parent", names, ["parent"], filters={"parenttype": WEBSHOP_ITEM}).keys())
			)
	codes = [row.item_code for row in website_items]
	if frappe.db.exists("DocType", "Item Website Specification"):
		with_specifications = set(
			get_rows(
				"Item Website Specification",
				"parent",
				names + codes,
				["parent"],
				filters={"parenttype": ["in", [WEBSHOP_ITEM, "Item"]]},
			)
		)
		contents["specifications"] = len(with_specifications)
	return contents


def render_report(report: dict) -> str:
	"""The report as the text an operator reads."""
	lines = [f"Webshop preflight, site {report['site']}, {report['generated_on']}"]
	if not report["webshop_installed"]:
		lines.append("This site has no webshop: nothing to migrate.")
		return "\n".join(lines)

	products = report["products"]
	lines += [
		f"{report['published_items']} published items (published = 1, sold = 0), grouped under "
		f"{products['total']} products: {products['with_variants']} with variants, {products['simple']} simple.",
		f"{products['sizes']} sellable sizes, {products['pages']} colour pages for the products nothing blocks.",
		f"{report['ready_products']} products ready, {report['blocked_products']} blocked.",
	]
	if dropped := report["payment_methods_not_carried"]:
		lines.append(
			f"Ways to pay Commera does not have, to replace before the switch: {', '.join(dropped)}."
		)
	if names := report["sold_offline"]:
		lines.append(
			f"Websites offline whose old shop still sells, to put online or to close before the switch: {', '.join(names)}."
		)
	if names := report["payment_keys_to_enter"]:
		lines.append(f"Ways to pay that come over switched off, to complete in Commera: {', '.join(names)}.")
	for title, bucket in (("Blockers", report["blockers"]), ("Warnings", report["warnings"])):
		if not bucket:
			continue
		lines.append(f"{title}:")
		for code, entry in sorted(bucket.items()):
			lines.append(f"  {code}: {len(entry['products'])} products, {entry['label']}")
			lines += [f"    {render_product(product)}" for product in entry["products"][:20]]
			if len(entry["products"]) > 20:
				lines.append(f"    ... and {len(entry['products']) - 20} more")
	if report["contents"]:
		lines.append("Contents with no place in Commera yet (published items that carry them):")
		lines += [f"  {key}: {count}" for key, count in sorted(report["contents"].items()) if count]
	return "\n".join(lines)


def render_product(product: dict) -> str:
	detail = f" ({product['detail']})" if product["detail"] is not None else ""
	codes = ", ".join(product["item_codes"][:5]) + (" ..." if len(product["item_codes"]) > 5 else "")
	return f"{product['product']} {product['item_name']}{detail}: {codes}"


def print_report():
	print(render_report(get_preflight_report()))
