# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt

from commera import telemetry
from commera.api.variant_pricing import set_variant_prices
from commera.catalog.attributes import (
	add_attribute_value_record,
	create_attribute_record,
	decorate_value_with_swatch,  # //// Neoffice — set_attribute_kind answers with the decorated values
	delete_swatch,
	read_attribute_values,
	read_attributes,
	rename_attribute_value_record,
	save_swatch,
)
from commera.catalog.collections import (
	COLLECTION_PAGE_LENGTH,
	add_collection_members,
	delete_collection_record,
	read_categories,
	read_collection_detail,
	read_collection_list,
	read_collections,
	read_default_category,
	remove_collection_members,
	rename_collection_record,
	save_category,
	save_collection,
)
from commera.catalog.detail import build_product_detail
from commera.catalog.listing import (
	PAGE_LENGTH,
	TOP_PRODUCTS_LIMIT,
	count_to_complete,  # //// Neoffice
	read_pricing_rows,
	read_product_list,
	read_top_products,
)
from commera.catalog.media import parse_image_urls
from commera.catalog.options import save_product_options_for_template
from commera.catalog.pricing import get_size_item_codes
from commera.catalog.product_media import save_photo  # //// Neoffice — see its header
from commera.catalog.product_sheet import read_specifications, save_sheet, search_products  # //// Neoffice
from commera.catalog.product_used import sell_used_unit as put_used_unit_on_sale  # //// Neoffice
from commera.catalog.products import (
	delete_product_chain,
	save_product,
	save_product_published,
	set_product_restock_level,
	update_product_doc,
)
from commera.catalog.publish import get_publish_blockers
from commera.catalog.variant_jobs import get_variant_job_status as read_variant_job_status
from commera.catalog.variant_jobs import retry_variant_job_run
from commera.category_tree import get_choices
from commera.commera_loyalty.sales import get_card_item  # //// Neoffice
from commera.core import run_once_per_request_key, stock_receipt_payload
from commera.data.product_taxonomy import (
	find_category,
	get_category_options,
	get_option_names,
	get_store_category_groups,
	search_categories,
)

# //// Neoffice — colour and size are designated on the attribute (option_kinds.py).
from commera.option_kinds import (
	COLOUR,
	FIELD,
	KINDS,
	SIZE,
	get_designations,
	get_shop_attribute,
	resolve_kind,
)
from commera.product_collections import CATEGORY
from commera.product_options import SIZE_ATTRIBUTE, get_default_stock_uom  # //// Neoffice
from commera.shipping.item_specs import save_package_specs
from commera.storefront_cache import bump_catalog_and_shop  # //// Neoffice
from commera.swatches import COLOUR_ATTRIBUTE, ensure_default_swatch, get_swatch_map  # //// Neoffice
from commera.webshop_catalog.stock import (  # //// Neoffice
	get_receiving_warehouse,
	get_stock_default_warehouse,
)

MAX_CATEGORY_RESULTS = 100


@frappe.whitelist()
@frappe.read_only()
def get_products(
	search: str | None = None,
	collection: str | None = None,
	disabled: int | None = None,
	published: int | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	sort_by: str = "updated",
	sort_order: str = "desc",
	conditions: list | str | None = None,
	shop: str | None = None,  # //// Neoffice — the products one shop sells
	to_complete: int | None = None,  # //// Neoffice — the products that lack something
):
	"""One call, one complete Products screen."""
	frappe.has_permission("Item", ptype="read", throw=True)
	return read_product_list(
		search=search,
		collection=collection,
		disabled=disabled,
		published=published,
		start=start,
		page_length=page_length,
		sort_by=sort_by,
		sort_order=sort_order,
		conditions=conditions,
		shop=shop,  # //// Neoffice
		to_complete=to_complete,  # //// Neoffice
	)


# //// Neoffice — added: the « To complete » tab's figure, apart so it never holds the list back
@frappe.whitelist()
@frappe.read_only()
def count_products_to_complete(
	search: str | None = None,
	collection: str | None = None,
	conditions: list | str | None = None,
	shop: str | None = None,
) -> int:
	frappe.has_permission("Item", ptype="read", throw=True)
	return count_to_complete(search, collection, conditions, shop)


@frappe.whitelist()
@frappe.read_only()
def get_pricing_rows(
	search: str | None = None,
	collection: str | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	sort_by: str = "updated",
	sort_order: str = "desc",
	conditions: list | str | None = None,
):
	"""One row per sellable option (Style Attribute Variant) for Pricing.vue."""
	frappe.has_permission("Item", ptype="read", throw=True)
	return read_pricing_rows(
		search=search,
		collection=collection,
		start=start,
		page_length=page_length,
		sort_by=sort_by,
		sort_order=sort_order,
		conditions=conditions,
	)


@frappe.whitelist()
@frappe.read_only()
def get_product(item_template: str):
	"""Everything one product's edit screen needs, in one call."""
	frappe.has_permission("Item", doc=item_template, ptype="read", throw=True)
	# //// Neoffice — the page of the gift card shows its amounts and its drawing instead of a price and photos.
	return {**build_product_detail(item_template), "is_gift_card": item_template == get_card_item()}


@frappe.whitelist()
@frappe.read_only()
def get_top_products(limit: int = TOP_PRODUCTS_LIMIT):
	"""Home screen bestsellers, one row per product template."""
	frappe.has_permission("Item", ptype="read", throw=True)
	frappe.has_permission("Sales Order", ptype="read", throw=True)
	return read_top_products(limit=limit)


@frappe.whitelist()
def get_categories(search_text: str | None = None):
	frappe.has_permission("Item Group", ptype="read", throw=True)
	return read_categories(search_text)


@frappe.whitelist()
def get_default_category() -> str | None:
	frappe.has_permission("Item Group", ptype="read", throw=True)
	return read_default_category()


@frappe.whitelist()
def get_category_choices(search_text: str | None = None, parent: str | None = None):
	frappe.has_permission("Item Group", ptype="read", throw=True)
	return get_choices(cstr(search_text).strip(), cstr(parent).strip())


@frappe.whitelist(methods=["POST"])
def create_category(title: str, top_level: bool | int = False, gst_hsn_code: str | None = None):
	frappe.has_permission("Item Group", ptype="create", throw=True)
	return save_category(title, cint(top_level), gst_hsn_code)


@frappe.whitelist()
def get_collections(search_text: str | None = None):
	frappe.has_permission(CATEGORY, ptype="read", throw=True)
	return read_collections(search_text)


@frappe.whitelist()
def list_collections(
	search: str | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	sort_by: str = "title",
	sort_order: str = "asc",
):
	frappe.has_permission(CATEGORY, ptype="read", throw=True)
	return read_collection_list(
		search=search, start=start, page_length=page_length, sort_by=sort_by, sort_order=sort_order
	)


@frappe.whitelist()
def get_collection_detail(
	collection: str, search: str | None = None, start: int = 0, page_length: int = COLLECTION_PAGE_LENGTH
):
	frappe.has_permission(CATEGORY, ptype="read", throw=True)
	return read_collection_detail(collection, search=search, start=start, page_length=page_length)


@frappe.whitelist(methods=["POST"])
def create_collection(title: str):
	collection = save_collection(title)
	telemetry.capture("collection_created")
	return collection


@frappe.whitelist(methods=["POST"])
def rename_collection(collection: str, title: str):
	frappe.has_permission(CATEGORY, ptype="write", throw=True)
	return rename_collection_record(collection, title)


@frappe.whitelist(methods=["POST"])
def delete_collection(collection: str):
	frappe.has_permission(CATEGORY, ptype="delete", throw=True)
	delete_collection_record(collection)


@frappe.whitelist(methods=["POST"])
def add_products_to_collection(item_templates: list | str, collection: str):
	return add_collection_members(item_templates, collection)


@frappe.whitelist(methods=["POST"])
def remove_products_from_collection(item_templates: list | str, collection: str):
	return remove_collection_members(item_templates, collection)


@frappe.whitelist()
def get_attribute_values(attribute: str):
	"""The colours and sizes this store already uses, so the create form suggests instead of retypes."""
	frappe.has_permission("Item Attribute", doc=attribute, ptype="read", throw=True)
	return read_attribute_values(attribute)


@frappe.whitelist()
def get_attributes():
	"""The Attributes screen: every Item Attribute with its values, swatches and a live usage count."""
	frappe.has_permission("Item Attribute", ptype="read", throw=True)
	return read_attributes()


@frappe.whitelist(methods=["POST"])
def create_attribute(name: str, values: list | str | None = None):
	"""A new attribute, with as many starting values as the owner typed, comma separated."""
	frappe.has_permission("Item Attribute", ptype="create", throw=True)
	return create_attribute_record(name, values)


@frappe.whitelist(methods=["POST"])
def add_attribute_value(attribute: str, value: str, abbreviation: str | None = None):
	"""Add one value to an existing attribute."""
	frappe.has_permission("Item Attribute", doc=attribute, ptype="write", throw=True)
	return add_attribute_value_record(attribute, value, abbreviation)


@frappe.whitelist(methods=["POST"])
def set_swatch(attribute: str, value: str, color: str | None = None, image: str | None = None):
	"""Give one attribute value a swatch — a colour, an image, or both."""
	frappe.has_permission("Item Attribute", doc=attribute, ptype="write", throw=True)
	return save_swatch(attribute, value, color, image)


@frappe.whitelist(methods=["POST"])
def rename_attribute_value(attribute: str, value: str, new_value: str):
	"""Rename one value when no product uses it."""
	frappe.has_permission("Item Attribute", doc=attribute, ptype="write", throw=True)
	return rename_attribute_value_record(attribute, value, new_value)


@frappe.whitelist(methods=["POST"])
def clear_swatch(attribute: str, value: str):
	"""Drop the swatch for one value. The value itself stays."""
	frappe.has_permission("Item Attribute", doc=attribute, ptype="write", throw=True)
	return delete_swatch(attribute, value)


@frappe.whitelist()
def get_product_types(category: str):
	frappe.has_permission("Item Attribute", ptype="read", throw=True)
	return get_store_category_groups(cstr(category).strip())


@frappe.whitelist()
def get_option_suggestions(product_type: str):
	frappe.has_permission("Item Attribute", ptype="read", throw=True)
	category = find_category(cstr(product_type))
	# //// Neoffice — the taxonomy's Color and Size are the shop's own colour and size attributes.
	return use_shop_attributes(get_category_options(category)) if category else []


def use_shop_attributes(options: list) -> list:
	"""//// Neoffice — added: see get_option_suggestions."""
	names = {COLOUR_ATTRIBUTE: get_shop_attribute(COLOUR), SIZE_ATTRIBUTE: get_shop_attribute(SIZE)}
	return [{**option, "name": names.get(option["name"], option["name"])} for option in options]


@frappe.whitelist(methods=["POST"])
def set_attribute_kind(attribute: str, kind: str = ""):
	"""//// Neoffice — added: what this attribute is in the shop (a colour, a size, or neither)."""
	frappe.has_permission("Item Attribute", doc=attribute, ptype="write", throw=True)
	if kind and kind not in KINDS:
		frappe.throw(_("Choose Colour or Size."))

	attribute_doc = frappe.get_doc("Item Attribute", attribute)
	attribute_doc.set(FIELD, kind)
	attribute_doc.save()
	if kind == COLOUR:
		for row in attribute_doc.item_attribute_values:
			ensure_default_swatch(attribute_doc.name, row.attribute_value)
	bump_catalog_and_shop()

	swatches = get_swatch_map(attribute_doc.name)
	return {
		"name": attribute_doc.name,
		"kind": resolve_kind(attribute_doc.name, get_designations()),
		"values": [
			decorate_value_with_swatch(row.attribute_value, swatches)
			for row in attribute_doc.item_attribute_values
		],
	}


@frappe.whitelist()
def get_taxonomy_option_names():
	frappe.has_permission("Item Attribute", ptype="read", throw=True)
	return get_option_names()


@frappe.whitelist()
def search_product_categories(query: str, limit: int = 20, excluded_verticals: str | list | None = None):
	frappe.has_permission("Item Attribute", ptype="read", throw=True)
	return search_categories(
		cstr(query),
		min(max(cint(limit), 1), MAX_CATEGORY_RESULTS),
		frozenset(cstr(vertical) for vertical in frappe.parse_json(excluded_verticals or "[]")),
	)


@frappe.whitelist(methods=["POST"])
def create_product(
	title: str,
	category: str | None = None,
	collections: list | str | None = None,
	options: list | str | None = None,
	price: float | str | None = None,
	sale_price: float | str | None = None,
	combinations: list | str | None = None,
	new_category: str | None = None,
	# //// Neoffice — from here, the fields of the ERP's item window.
	item_code: str | None = None,
	description: str | None = None,
	is_stock_item: int | str | None = None,
	opening_stock: float | str | None = None,
	warehouse: str | None = None,
	buying_price: float | str | None = None,
	stock_uom: str | None = None,
):
	product = save_product(
		title,
		category,
		collections,
		options,
		price,
		sale_price,
		combinations,
		new_category,
		# //// Neoffice — what the ERP's item window also asks, so a product made here is the ERP's item.
		item_code=item_code,
		description=description,
		is_stock_item=is_stock_item,
		opening_stock=opening_stock,
		warehouse=warehouse,
		buying_price=buying_price,
		stock_uom=stock_uom,
	)
	telemetry.capture("product_created", {"source": "options" if frappe.parse_json(options) else "manual"})
	return product


@frappe.whitelist()
def get_new_product_defaults() -> dict:
	"""//// Neoffice — added: what the Add product window starts from, as the ERP's item window does."""
	frappe.has_permission("Item", ptype="create", throw=True)
	# The store sells what is in its own warehouse: the ERP's defaults only where it has none.
	shop = get_receiving_warehouse()
	# //// Neoffice — get_stock_default_warehouse, not Stock Settings: ERPNext 16 keeps it on the Company
	warehouse = shop or frappe.defaults.get_user_default("default_warehouse") or get_stock_default_warehouse()
	# //// Neoffice — the list is that of the store's company.
	company = frappe.db.get_value("Warehouse", shop, "company") if shop else None
	company = company or frappe.defaults.get_user_default("company")
	warehouses = frappe.get_all(
		"Warehouse",
		filters={"is_group": 0, "disabled": 0, **({"company": company} if company else {})},
		pluck="name",
		order_by="name asc",
	)
	return {
		"stock_uom": get_default_stock_uom(),
		"uoms": frappe.get_all("UOM", filters={"enabled": 1}, pluck="name", order_by="name asc"),
		"warehouse": warehouse if warehouse in warehouses else (warehouses[0] if warehouses else None),
		"warehouses": warehouses,
	}


@frappe.whitelist(methods=["POST"])
def save_product_options(
	item_template: str | int,
	add: list | str | None = None,
	remove: list | str | None = None,
	option_attribute: str | None = None,
	options: list | str | None = None,
):
	frappe.has_permission("Item", doc=item_template, ptype="write", throw=True)
	frappe.has_permission("Item", ptype="create", throw=True)
	return save_product_options_for_template(
		item_template, add=add, remove=remove, option_attribute=option_attribute, options=options
	)


@frappe.whitelist(methods=["GET"])
def get_variant_job_status(job_id: str):
	return read_variant_job_status(job_id)


@frappe.whitelist(methods=["POST"])
def retry_variant_job(job_id: str):
	return retry_variant_job_run(job_id)


@frappe.whitelist(methods=["POST"])
def update_product(
	item_template: str,
	title: str | None = None,
	category: str | None = None,
	description: str | None = None,
	disabled: int | str | None = None,
	collections: list | str | None = None,
	tax_template: str | None = None,
	gst_hsn_code: str | None = None,
):
	"""`tax_template` "" resets the product to its category's rate; `gst_hsn_code` "" clears the code."""
	frappe.has_permission("Item", doc=item_template, ptype="write", throw=True)
	return update_product_doc(
		item_template,
		title=title,
		category=category,
		description=description,
		disabled=disabled,
		collections=collections,
		tax_template=tax_template,
		gst_hsn_code=gst_hsn_code,
	)


# //// Neoffice — added: what a seller sets beyond upstream's fields (catalog/product_sheet.py), and the products to pick.
@frappe.whitelist(methods=["POST"])
def save_product_sheet(item_template: str, sheet: dict | str):
	frappe.has_permission("Item", doc=item_template, ptype="write", throw=True)
	sheet = frappe.parse_json(sheet)
	if not isinstance(sheet, dict) or not sheet:
		frappe.throw(_("There is nothing to save."))
	save_sheet(item_template, sheet)
	return {"name": item_template}


# //// Neoffice — see save_product_sheet
@frappe.whitelist()
@frappe.read_only()
def search_sheet_products(
	search_text: str | None = None, left_out: str | None = None, with_specifications: bool | int = False
) -> list[dict]:
	frappe.has_permission("Item", ptype="read", throw=True)
	return search_products(cstr(search_text), left_out, bool(cint(with_specifications)))


# //// Neoffice — see save_product_sheet
@frappe.whitelist()
@frappe.read_only()
def get_product_specifications(item_template: str) -> list[dict]:
	"""To copy them on another product."""
	frappe.has_permission("Item", doc=item_template, ptype="read", throw=True)
	return read_specifications(frappe.get_cached_doc("Item", item_template))


# //// Neoffice — see save_product_sheet
@frappe.whitelist()
@frappe.read_only()
def get_brand_choices(search_text: str | None = None) -> list[dict]:
	frappe.has_permission("Item", ptype="read", throw=True)
	filters = {"name": ["like", f"%{cstr(search_text)}%"]} if search_text else {}
	names = frappe.get_all("Brand", filters=filters, pluck="name", order_by="name asc", limit=100)
	return [{"label": name, "value": name} for name in names]


@frappe.whitelist(methods=["POST"])
def delete_product(item_template: str | int):
	"""Remove a product nothing refers to, options and sellable sizes included."""
	frappe.has_permission("Item", doc=item_template, ptype="delete", throw=True)
	return delete_product_chain(item_template)


@frappe.whitelist(methods=["POST"])
def set_restock_level(item_template: str | int, level: int | str):
	"""The stock level this product reads as low at, written to Item.safety_stock on every size."""
	frappe.has_permission("Item", doc=item_template, ptype="write", throw=True)
	return set_product_restock_level(item_template, level)


@frappe.whitelist(methods=["POST"])
def set_variant_published(style_attribute_variant: str, publish: int | str):
	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	variant.check_permission("write")

	publish = cint(publish)
	if publish:
		blockers = get_publish_blockers([variant.name])[variant.name]
		if blockers:
			frappe.throw(_("Cannot publish yet: {0}").format(", ".join(blockers)))

	was_published = variant.is_published
	variant.is_published = publish
	variant.save()
	if publish and not was_published:
		telemetry.capture("product_published")

	return {"name": variant.name, "is_published": bool(variant.is_published)}


@frappe.whitelist(methods=["POST"])
def add_product_images(style_attribute_variant: str, file_urls: list | str):
	"""Attach already-uploaded files to an option, then report what still blocks publishing."""
	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	variant.check_permission("write")
	variant.add_images(parse_image_urls(file_urls))
	variant.reload()

	return {
		"name": variant.name,
		"images": [row.image for row in variant.images],
		"blockers": get_publish_blockers([variant.name])[variant.name],
	}


@frappe.whitelist(methods=["POST"])
def remove_product_image(style_attribute_variant: str, file_url: str):
	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	variant.remove_image(file_url)
	variant.reload()

	return {
		"name": variant.name,
		"images": [row.image for row in variant.images],
		"blockers": get_publish_blockers([variant.name])[variant.name],
	}


# //// Neoffice — added method (no upstream equivalent), see catalog/product_media.py
@frappe.whitelist(methods=["POST"])
def save_product_photo(
	style_attribute_variant: str,
	file_url: str,
	description: str | None = None,
	focus: str | None = None,
	replaced_by: str | None = None,
):
	"""Say what a photo shows, choose the point a crop keeps, or put another photo in its place."""
	return save_photo(style_attribute_variant, file_url, description, focus, replaced_by)


@frappe.whitelist(methods=["POST"])
def move_product_image(style_attribute_variant: str, file_url: str, position: int | str = 0):
	"""Put one photo at a position, 0 being the cover. Undoing a removal puts the photo back where it was."""
	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	variant.check_permission("write")
	moved = next((row for row in variant.images if row.image == file_url), None)
	if not moved:
		frappe.throw(_("Image not found on this variant: {0}").format(file_url))

	rows = [row for row in variant.images if row is not moved]
	rows.insert(max(0, min(cint(position), len(rows))), moved)
	for index, row in enumerate(rows, start=1):
		row.idx = index
	variant.images = rows
	variant.save()

	return {"name": variant.name, "images": [row.image for row in variant.images]}


@frappe.whitelist(methods=["POST"])
def save_product_prices(style_attribute_variant: str, size_prices: list | str):
	"""Edit the per-size default and sale prices of one option."""
	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	return variant.save_size_prices(size_prices)


@frappe.whitelist(methods=["POST"])
def set_variant_price(
	style_attribute_variant: str,
	default_rate: float | str | None = None,
	sale_rate: float | str | None = None,
):
	for rate in (default_rate, sale_rate):
		if rate is not None and flt(rate) <= 0:
			frappe.throw(_("Enter a price above zero. A price cannot be removed once it is set."))

	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	variant.check_permission("write")

	return set_variant_prices(
		variant.item_style,
		default_rate=default_rate,
		sale_rate=sale_rate,
		overwrite_existing=1,
		style_attribute_variant_list=[style_attribute_variant],
	)


@frappe.whitelist(methods=["POST"])
def save_all_variant_values(
	item_template: str,
	default_rate: float | str | None = None,
	sale_rate: float | str | None = None,
	weight: float | str | None = None,
	length: float | str | None = None,
	width: float | str | None = None,
	height: float | str | None = None,
):
	frappe.has_permission("Item", doc=item_template, ptype="write", throw=True)
	for rate in (default_rate, sale_rate):
		if rate is not None and flt(rate) <= 0:
			frappe.throw(_("Enter a price above zero. A price cannot be removed once it is set."))
	specs = {
		key: flt(value)
		for key, value in {"weight": weight, "length": length, "width": width, "height": height}.items()
		if value is not None
	}
	if any(value < 0 for value in specs.values()):
		frappe.throw(_("Weight and package size cannot be negative."))

	if default_rate is not None or sale_rate is not None:
		set_variant_prices(
			item_template, default_rate=default_rate, sale_rate=sale_rate, overwrite_existing=1
		)
	if specs:
		save_package_specs(get_size_item_codes(item_template), specs)


@frappe.whitelist(methods=["POST"])
def receive_product_stock(
	style_attribute_variant: str,
	received_quantities: dict | str,
	valuation_rates: dict | str | None = None,
	request_key: str | None = None,
):
	"""Take stock in against one option - a submitted Material Receipt into the shop warehouse."""
	variant = frappe.get_doc("Style Attribute Variant", style_attribute_variant)
	return run_once_per_request_key(
		"catalog.receive_stock",
		request_key,
		[variant.name, *stock_receipt_payload(received_quantities, valuation_rates)],
		lambda: {"stock_entry": variant.book_stock_receipt(received_quantities, valuation_rates)},
	)


# //// Neoffice — added method (no upstream equivalent), see catalog/product_used.py
@frappe.whitelist(methods=["POST"])
def sell_used_unit(
	item_code: str,
	grade: str,
	price: float | str,
	cost: float | str,
	defects: list | str | None = None,
	guarantee_months: int | str = 0,
	serial_no: str | None = None,
	contents: list | str | None = None,
	request_key: str | None = None,
):
	"""Put one used unit of a product on sale: its item, its page, its piece of stock."""
	asked = [item_code, grade, cstr(price), cstr(cost), defects, cstr(guarantee_months), serial_no, contents]
	return run_once_per_request_key(
		"catalog.sell_used_unit",
		request_key,
		asked,
		lambda: put_used_unit_on_sale(
			item_code, grade, price, cost, defects, guarantee_months, serial_no, contents
		),
	)


@frappe.whitelist(methods=["POST"])
def set_product_published(item_template: str, publish: int | str):
	"""Publish or unpublish every option of a product in one go.

	Options that are not ready are skipped rather than failing the whole request, and come back named.
	"""
	result, went_live = save_product_published(item_template, publish)
	if went_live:
		telemetry.capture("product_published")
	return result
