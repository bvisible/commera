# //// Neoffice — added file (no upstream equivalent)
"""The seventeen fields the shop had put on the ERP's Item leave it for the Website Item (shop_sheet.py), what the shop
shows today winning where the two differ. A copy is kept in a file first, and the columns of the Item's table stay."""

import json
import os

import frappe
from frappe.custom.doctype.custom_field.custom_field import delete_custom_fields
from frappe.utils import create_batch, cstr, now_datetime

from commera.catalog import collection_products as collections
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.storefront.cache import bump_catalog
from commera.webshop_catalog import content, shop_sheet, website_items
from commera.webshop_catalog.fields import install_fields, is_ours

SECTION = "custom_webshop_content_section"
CHOICES = {
	"custom_price_on_request": shop_sheet.PRICE_ON_REQUEST,
	"custom_on_backorder": shop_sheet.BACKORDER,
	"custom_exclude_from_google_shopping": shop_sheet.KEPT_OUT_OF_GOOGLE,
	"custom_google_product_category": shop_sheet.GOOGLE_CATEGORY,
}
SHORT, LONG = "custom_short_description", "custom_long_description"
# {field of the Item: its child table}
TABLES = {
	"website_specifications": "Item Website Specification",
	"custom_product_blocks": "Commera Product Block",
	"custom_condition_points": "Commera Condition Point",
	"custom_collections": "Product Collection",
}
OURS = (
	SECTION,
	*CHOICES,
	SHORT,
	LONG,
	"website_specifications",
	"custom_product_blocks",
	"custom_condition_points",
)
SAMPLE = "custom_is_sample_product"
SIZES = ("custom_package_length", "custom_package_width", "custom_package_height")
# Made without the mark of the app, so named one by one. The sizes were hidden wherever the ERP has its own.
OF_UPSTREAM = ("custom_ecommerce_tab", "custom_ecommerce_variant_grid", "custom_collections", SAMPLE, *SIZES)


def execute():
	leaving = [field for field in OURS if is_ours("Item", field)]
	leaving += [f for f in OF_UPSTREAM if frappe.db.exists("Custom Field", {"dt": "Item", "fieldname": f})]
	if not leaving:
		return
	items, rows = read_items(leaving), read_children(leaving)
	if items or rows:
		print(f"Shop fields of the Item kept in {keep_a_copy(items, rows)}")
	# Patches run before `after_migrate` makes the fields: this patch makes the ones it fills.
	install_fields("shop_sheet", "samples")
	if website_items.has_website_items():
		move_texts(items)
		move_tables(rows)
		move_choices(items)
	mark_samples([code for code, row in items.items() if row.get(SAMPLE)])
	file_products(rows.get("custom_collections", {}))
	for field in set(TABLES) & set(leaving):
		if frappe.db.table_exists(TABLES[field]):
			frappe.db.delete(TABLES[field], {"parenttype": "Item", "parentfield": field})
	delete_custom_fields({"Item": leaving})
	frappe.db.delete("Property Setter", {"doc_type": "Item", "field_name": ("in", leaving)})
	frappe.clear_cache(doctype="Item")
	bump_catalog()


def read_items(leaving: list) -> dict[str, frappe._dict]:
	"""{item: what it holds}, for those that hold something."""
	single = (*CHOICES, SHORT, LONG, SAMPLE, *SIZES)
	fields = [f for f in single if f in leaving and frappe.db.has_column("Item", f)]
	if not fields:
		return {}
	item = frappe.qb.DocType("Item")
	found = (
		frappe.qb.from_(item).select(item.name, item.variant_of, *[item[f] for f in fields]).run(as_dict=True)
	)
	return {row.name: row for row in found if any(row[f] for f in fields)}


def read_children(leaving: list) -> dict[str, dict[str, list]]:
	"""{field: {item: its rows}}"""
	found = {}
	for field, doctype in TABLES.items():
		if field not in leaving or not frappe.db.table_exists(doctype):
			continue
		child = frappe.qb.DocType(doctype)
		query = (
			frappe.qb.from_(child)
			.select("*")
			.where((child.parenttype == "Item") & (child.parentfield == field))
		)
		for row in query.orderby(child.idx).run(as_dict=True):
			found.setdefault(field, {}).setdefault(row.parent, []).append(row)
	return found


def keep_a_copy(items: dict, rows: dict) -> str:
	# Not in private/backups: the bench empties that folder of what is a day old.
	folder = frappe.get_site_path("private", "commera")
	os.makedirs(folder, exist_ok=True)
	path = os.path.join(folder, f"item-shop-fields-{now_datetime():%Y%m%d-%H%M%S}.json")
	with open(path, "w") as file:
		json.dump({"items": items, "rows": rows}, file, default=str, ensure_ascii=False, indent=1)
	return path


def mark_samples(codes: list) -> None:
	for product in collections.get_product_configurators(codes).values() if codes else ():
		frappe.db.set_value("Style Attribute Configurator", product, SAMPLE, 1)


def file_products(rows: dict) -> None:
	"""The collections already hold these products: this puts back the ones an old save had missed."""
	products = collections.get_product_configurators(rows) if rows else {}
	for code, product in products.items():
		collections.sync_mirrored_categories(product, [row.item_group for row in rows[code]])


def is_product(code: str) -> bool:
	"""A page reads the texts of a product: those copied on its variants were never shown."""
	return bool(frappe.db.exists("Item", code)) and not frappe.db.get_value("Item", code, "variant_of")


def move_texts(items: dict) -> None:
	shown = {
		code: row for code, row in items.items() if not row.variant_of and (row.get(SHORT) or row.get(LONG))
	}
	said = shop_sheet.read_products(
		shown, [shop_sheet.SHORT_TEXT, shop_sheet.LONG_TEXT, shop_sheet.OTHER_LONG_TEXT]
	)
	for code, row in shown.items():
		sheet, values = said[code], {}
		short, long = cstr(row.get(SHORT)), cstr(row.get(LONG))
		if shop_sheet.has_text(short) and short.strip() != sheet[shop_sheet.SHORT_TEXT].strip():
			values[shop_sheet.SHORT_TEXT] = short
		on_sheet = sheet[shop_sheet.LONG_TEXT] or sheet[shop_sheet.OTHER_LONG_TEXT]
		if shop_sheet.has_text(long) and long.strip() != on_sheet.strip():
			values[shop_sheet.LONG_TEXT] = long
		if values:
			shop_sheet.write_product(code, values)
			print(f"{code}: {', '.join(values)} taken from the Item")


def move_tables(rows: dict) -> None:
	for code, points in rows.get("custom_condition_points", {}).items():
		if frappe.db.exists("Item", code):
			kept = [{"kind": row.kind, "text": row.text, "image": row.image} for row in points]
			write_table(code, {}, {shop_sheet.CONDITION_POINTS: kept})
	for code, specifications in rows.get("website_specifications", {}).items():
		if not is_product(code):
			continue
		wanted = [{"label": row.label, "description": row.description} for row in specifications]
		held = shop_sheet.read_products([code], tables=[shop_sheet.SPECIFICATIONS])[code]
		if wanted != pick(held[shop_sheet.SPECIFICATIONS], ("label", "description")):
			write_table(code, {}, {shop_sheet.SPECIFICATIONS: wanted})
	for code, blocks in rows.get("custom_product_blocks", {}).items():
		if is_product(code):
			move_blocks(code, blocks)


def move_blocks(code: str, blocks: list) -> None:
	held = shop_sheet.read_products(
		[code], [shop_sheet.OTHER_VIDEO], [shop_sheet.VIDEOS, shop_sheet.TABS, shop_sheet.OFFERS]
	)[code]
	videos = [
		{"title": row.title or None, "url": row.url or row.file, "poster": row.poster or None}
		for row in blocks
		if row.block_type == "Video" and (row.url or row.file)
	]
	tabs = [{"label": row.title, "content": row.content} for row in blocks if row.block_type == "Tab"]
	offers = [
		{"offer_title": row.title, "offer_subtitle": row.subtitle, "offer_details": row.content}
		for row in blocks
		if row.block_type == "Offer"
	]
	values, tables = {}, {}
	shown = [{field: video[field] or None for field in video} for video in content.get_videos(held)]
	# The shop served until Commera is switched on shows what the sheet holds: a film it has besides stays.
	if any(video not in shown for video in videos):
		values[shop_sheet.OTHER_VIDEO] = ""
		tables[shop_sheet.VIDEOS] = [as_video_row(video) for video in videos]
	if tabs and tabs != pick(held[shop_sheet.TABS], ("label", "content")):
		values["show_tabbed_section"] = 1
		tables[shop_sheet.TABS] = tabs
	fields = ("offer_title", "offer_subtitle", "offer_details")
	if offers and pick(offers, fields) != pick(held[shop_sheet.OFFERS], fields):
		tables[shop_sheet.OFFERS] = offers
	if tables:
		write_table(code, values, tables)


def as_video_row(video: dict) -> dict:
	row, url = {"title": video["title"], "poster": video["poster"]}, cstr(video["url"])
	if url.startswith("/files/"):
		return {**row, "source": "Hosted file", "file": url}
	return {**row, "source": "Vimeo" if "vimeo." in url.lower() else "YouTube", "url": url}


def pick(rows: list, fields: tuple) -> list[dict]:
	return [{field: row.get(field) or None for field in fields} for row in rows]


def write_table(code: str, values: dict, tables: dict) -> None:
	shop_sheet.write_product(code, values, tables)
	print(f"{code}: {', '.join(tables)} taken from the Item")


def move_choices(items: dict) -> None:
	"""The products first: a variant without a sheet of its own says what its product's says. What only the sheet has
	ticked stays: the shop that serves until Commera is switched on reads it there."""
	models = {code for code, row in items.items() if not row.variant_of and any(map(row.get, CHOICES))}
	variants = []
	for chunk in create_batch(list(models), IN_CLAUSE_CHUNK_SIZE):
		variants += frappe.get_all("Item", filters={"variant_of": ("in", chunk)}, pluck="name")
	# Read before anything is written: the first sheet made for a variant gives one to each of the others.
	have = shop_sheet.read_rows(variants)
	followers = [code for code in variants if code not in have]
	for code, row in sorted(items.items(), key=lambda found: bool(found[1].variant_of)):
		values = {field: row[old] for old, field in CHOICES.items() if row.get(old)}
		if not values:
			continue
		if shop_sheet.write_item(code, values):
			print(f"{code}: {', '.join(values)} taken from the Item")
	keep_the_choices_of_variants(items, followers)


def keep_the_choices_of_variants(items: dict, followers: list) -> None:
	"""A variant that did not say what its product said goes on not saying it."""
	for code in followers:
		held = items.get(code) or {}
		said = shop_sheet.read_sizes([code], list(CHOICES.values())).get(code, {})
		wrong = {
			field: held.get(old) or (None if field == shop_sheet.GOOGLE_CATEGORY else 0)
			for old, field in CHOICES.items()
			if old != "custom_exclude_from_google_shopping"  # a product kept out keeps out all its variants
			and cstr(held.get(old) or "") != cstr(said.get(field) or "")
		}
		# Without its own, a variant takes the Google category of its product anyway.
		if wrong.get(shop_sheet.GOOGLE_CATEGORY, "") is None:
			del wrong[shop_sheet.GOOGLE_CATEGORY]
		if wrong:
			shop_sheet.write_item(code, wrong)
