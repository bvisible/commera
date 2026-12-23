# //// Neoffice — added file (no upstream equivalent)
"""What a seller sets on a product beyond upstream's fields, written where the shop reads it and on the Website Item
the product follows: neither puts the other's former words back."""

import html
import re
from types import SimpleNamespace

import frappe
from frappe import _
from frappe.query_builder import Order
from frappe.query_builder.functions import Max
from frappe.utils import cint, cstr, escape_html, strip_html

from commera import merchant_feed_rules
from commera.catalog import product_google, product_media
from commera.catalog.pricing import get_size_prices
from commera.loyalty.recommendations import ONLY_PICKED_FIELD, get_picked_pages
from commera.webshop_catalog import content, ranking, website_items
from commera.webshop_catalog.condition import FIELD as CONDITION_FIELD
from commera.webshop_catalog.stock import sells_everything_out_of_stock
from commera.webshop_catalog.storefront import PRICE_ON_REQUEST_FIELD

PAGE = "Style Attribute Variant"
CONFIGURATOR = "Style Attribute Configurator"
CONDITIONS = ("New", "Refurbished", "Second-hand")
GOOGLE_CATEGORY_FIELD = "custom_google_product_category"
MAX_ROWS = 50
MAX_SIZES = 500
MAX_LEAD_DAYS = 365
MAX_FOUND = 20

# What each size carries on its own item, set for the whole product: {key: (field of the Item, field of its Website Item)}.
SIZE_FIELDS = {
	"price_on_request": (PRICE_ON_REQUEST_FIELD, None),
	"backorder": ("custom_on_backorder", "on_backorder"),
	"lead_time_days": ("lead_time_days", None),
	"condition": (CONDITION_FIELD, "item_condition"),
	"kept_out_of_google": (merchant_feed_rules.ITEM_EXCLUDED, merchant_feed_rules.EXCLUDED),
	"google_category": (GOOGLE_CATEGORY_FIELD, None),
}
# The blocks of the page set here.
BLOCK_KINDS = {"videos": "Video", "tabs": "Tab", "offers": "Offer"}
BLOCK_ORDER = ("Video", "Tab", "Offer")


# Reading


def read_sheet(item_template: str, item_codes: list, pages: list) -> dict:
	"""`item_codes`: what the product's pages sell; `pages`: those pages, the first one first."""
	item = frappe.get_cached_doc("Item", item_template)
	configurator = get_configurator(item_template)
	sized, varies = read_size_values(item_codes or [item_template])
	return {
		"short_description": item.get(content.SHORT_DESCRIPTION_FIELD) or "",
		"specifications": read_specifications(item),
		"tabs": read_blocks(item, "Tab", ("title", "content")),
		"offers": read_blocks(item, "Offer", ("title", "subtitle", "content")),
		"videos": product_media.read_videos(item),
		"recommended": read_recommended(configurator),
		"only_picked": bool(get_only_picked(configurator)),
		"featured": is_featured(pages),
		"brand": item.brand or "",
		**sized,
		"varies": varies,
		"sells_out_of_stock": bool(sells_everything_out_of_stock()),
		"keeps_stock": keeps_stock(item_codes or [item_template]),
	}


def read_shown_description(item_template: str, description: str | None) -> str | None:
	"""The text under the product: the long one of the page when it has one, else the item's own."""
	return content.get_long_description(item_template) or description


def read_size_values(item_codes: list) -> tuple[dict, list]:
	"""What every size shares, and the keys on which they differ (None there: no choice shows as made)."""
	meta = frappe.get_meta("Item")
	fields = {key: field for key, (field, _target) in SIZE_FIELDS.items() if meta.has_field(field)}
	rows = frappe.get_all("Item", filters={"name": ["in", item_codes]}, fields=list(fields.values()))
	values, varies = {}, []
	for key in SIZE_FIELDS:
		found = {clean_size_value(key, row.get(fields[key])) for row in rows} if key in fields else set()
		if len(found) > 1:
			varies.append(key)
		values[key] = found.pop() if len(found) == 1 else None
	return values, varies


def clean_size_value(key: str, value):
	if key == "condition":
		return value if value in CONDITIONS else CONDITIONS[0]
	if key == "lead_time_days":
		return min(max(cint(value), 0), MAX_LEAD_DAYS)
	if key == "google_category":
		return cstr(value).strip()
	return bool(cint(value))


def keeps_stock(item_codes: list) -> bool:
	"""False for a service, which never runs out: there is nothing to choose for an empty shelf."""
	return bool(frappe.db.exists("Item", {"name": ["in", item_codes], "is_stock_item": 1}))


def as_plain_text(value: str | None) -> str:
	"""The value of a specification on one line: its field holds HTML, the page asks a word or two."""
	spaced = re.sub(r"<(br|/p|/div|/li)[^>]*>", " ", cstr(value), flags=re.IGNORECASE)
	return " ".join(html.unescape(strip_html(spaced)).split())


def read_specifications(item) -> list[dict]:
	return [
		{"label": row.label, "value": as_plain_text(row.description)}
		for row in item.get("website_specifications") or []
		if row.label
	]


def read_blocks(item, block_type: str, fields: tuple) -> list[dict]:
	return [
		{field: row.get(field) or "" for field in fields}
		for row in item.get(content.BLOCKS_FIELD) or []
		if row.block_type == block_type
	]


def get_configurator(item_template: str) -> str | None:
	return frappe.db.get_value(CONFIGURATOR, {"item_template": item_template})


def get_only_picked(configurator: str | None) -> int:
	if not configurator or not frappe.get_meta(CONFIGURATOR).has_field(ONLY_PICKED_FIELD):
		return 0
	return cint(frappe.db.get_value(CONFIGURATOR, configurator, ONLY_PICKED_FIELD))


def is_featured(pages: list) -> bool:
	if not pages or not ranking.is_ready():
		return False
	return bool(frappe.db.exists(PAGE, {"name": ["in", pages], ranking.FIELD: [">", 0]}))


def read_recommended(configurator: str | None) -> list[dict]:
	return describe_pages(get_picked_pages(configurator)) if configurator else []


def describe_pages(names: list) -> list[dict]:
	"""What the seller recognises a picked product by, in the order of `names`; a page since deleted is left out."""
	if not names:
		return []
	filters = {"name": ["in", names]}
	pages = {
		row.name: row
		for row in frappe.get_all(
			PAGE, filters=filters, fields=["name", "item_style", "display_name", "is_published"]
		)
	}
	products = {"name": ["in", [page.item_style for page in pages.values()]]}
	titles = dict(frappe.get_all("Item", filters=products, fields=["name", "item_name"], as_list=True))
	images, codes = {}, {}
	children = {"parent": ["in", list(pages)], "parenttype": PAGE}
	for row in frappe.get_all(
		"Website Slideshow Item", filters=children, fields=["parent", "image"], order_by="idx asc"
	):
		images.setdefault(row.parent, row.image)
	for row in frappe.get_all("Color Size Item", filters=children, fields=["parent", "item_code"]):
		codes.setdefault(row.parent, []).append(row.item_code)
	prices = get_size_prices([code for of_page in codes.values() for code in of_page])

	def get_price(page):
		rates = [prices.get(cstr(code), {}) for code in codes.get(page, [])]
		found = [rate.get("sale_rate") or rate.get("default_rate") for rate in rates]
		return min((price for price in found if price), default=None)

	return [
		{
			"product": pages[name].item_style,
			"title": titles.get(pages[name].item_style) or pages[name].display_name,
			"image": images.get(name),
			"price": get_price(name),
			"is_published": bool(pages[name].is_published),
		}
		for name in names
		if name in pages
	]


# Writing


def save_sheet(item_template: str, sheet: dict) -> None:
	"""Write the keys `sheet` names, and no other."""
	if unknown := set(sheet) - set(WRITERS) - set(SIZE_FIELDS):
		frappe.throw(_("Unknown field: {0}").format(", ".join(sorted(unknown))))
	item = frappe.get_doc("Item", item_template)
	copy = SimpleNamespace(values={}, tables={}, for_all={})
	after_save = [write(item, sheet[key], copy) for key, write in WRITERS.items() if key in sheet]
	sized = read_asked_size_values(sheet, copy)
	item.update(sized)
	item.save()
	write_sizes(item, sized)
	for later in filter(None, after_save):
		later()
	if any(key in sheet for key in BLOCK_KINDS):
		copy_blocks(item, copy)
	website_items.write_content(item.name, copy.values, copy.tables, copy.for_all)
	website_items.refresh_pages(get_pages(item.name))


def read_asked_size_values(sheet: dict, copy) -> dict:
	meta = frappe.get_meta("Item")
	asked = {}
	for key, (field, target) in SIZE_FIELDS.items():
		if key not in sheet or not meta.has_field(field):
			continue
		if key == "condition" and sheet[key] not in CONDITIONS:
			frappe.throw(_("Choose the condition of the product."))
		if key == "lead_time_days" and not 0 <= cint(sheet[key]) <= MAX_LEAD_DAYS:
			frappe.throw(_("Enter a number of days between 0 and {0}.").format(MAX_LEAD_DAYS))
		value = clean_size_value(key, sheet[key])
		asked[field] = int(value) if isinstance(value, bool) else value
		if target:
			copy.for_all[target] = asked[field]
	return asked


def write_sizes(item, values: dict) -> None:
	"""Each size is saved once, as in the ERP, and only if it changes. The product's own item has the values too: a size
	added later takes them."""
	if not values:
		return
	for code in frappe.get_all("Item", filters={"variant_of": item.name}, pluck="name"):
		size = frappe.get_doc("Item", code)
		if all(cstr(size.get(field)) == cstr(value) for field, value in values.items()):
			continue
		size.update(values)
		# The caller announces what it changes: this save is no change of the product's details (plugin_events).
		size.flags.commera_announced_by_caller = True
		size.save()


def write_short_description(item, value, copy):
	item.set(content.SHORT_DESCRIPTION_FIELD, cstr(value).strip())
	copy.values["short_description"] = item.get(content.SHORT_DESCRIPTION_FIELD)


def write_specifications(item, rows, copy):
	"""A value left as it was keeps its own HTML; one typed here is plain text."""
	kept = {
		(cstr(row.label).strip(), as_plain_text(row.description)): row.description
		for row in item.get("website_specifications") or []
	}
	wanted = []
	for row in check_rows(rows):
		label, value = cstr(row.get("label")).strip(), " ".join(cstr(row.get("value")).split())
		if not label and not value:
			continue
		if not label:
			frappe.throw(_("Name the specification « {0} ».").format(value))
		wanted.append({"label": label, "description": kept.get((label, value)) or escape_html(value)})
	item.set("website_specifications", wanted)

	def copy_rows():
		rows = [{"label": row.label, "description": row.description} for row in item.website_specifications]
		copy.tables["website_specifications"] = rows

	return copy_rows


def write_blocks(kind: str):
	def write(item, rows, copy):
		wanted = []
		for row in check_rows(rows):
			title = cstr(row.get("title")).strip()
			text = cstr(row.get("content")).strip()
			subtitle = cstr(row.get("subtitle")).strip() if kind == "Offer" else ""
			if not title and not subtitle and not content_is_there(text):
				continue
			if not title:
				frappe.throw(_("Give each tab and each notice a title."))
			wanted.append({"block_type": kind, "title": title, "subtitle": subtitle, "content": text})
		set_blocks(item, kind, wanted)

	return write


def set_blocks(item, kind: str, wanted: list) -> None:
	fields = ("block_type", "title", "subtitle", "url", "file", "poster", "content")
	others = [
		{field: row.get(field) for field in fields}
		for row in item.get(content.BLOCKS_FIELD) or []
		if row.block_type != kind
	]
	blocks = sorted([*others, *wanted], key=lambda block: BLOCK_ORDER.index(block["block_type"]))
	item.set(content.BLOCKS_FIELD, blocks)


def content_is_there(text: str) -> bool:
	return bool(strip_html(text).strip()) or "<img" in text


def copy_blocks(item, copy) -> None:
	"""The follow makes the item's videos, tabs and notices exactly the Website Item's as soon as that one has any: once
	one kind is written here, all three are copied."""
	videos, tabs, offers = [], [], []
	for row in item.get(content.BLOCKS_FIELD) or []:
		if row.block_type == "Video":
			videos.append(as_website_item_video(row))
		elif row.block_type == "Tab":
			tabs.append({"label": row.title, "content": row.content})
		elif row.block_type == "Offer":
			offers.append(
				{"offer_title": row.title, "offer_subtitle": row.subtitle, "offer_details": row.content}
			)
	copy.tables.update(videos=videos, tabs=tabs, offers=offers)
	# The one video the old shop kept in a field of its own is among the others now.
	copy.values.update(neoffice_video_url="", show_tabbed_section=int(bool(tabs)))


def as_website_item_video(row) -> dict:
	link = row.url or row.file or ""
	video = {"title": row.title, "poster": row.poster}
	if link.startswith("/files/"):
		return {**video, "source": "Hosted file", "file": link}
	return {**video, "source": "Vimeo" if "vimeo." in link.lower() else "YouTube", "url": link}


def write_brand(item, value, copy):
	brand = cstr(value).strip()
	if brand and not frappe.db.exists("Brand", brand):
		frappe.throw(_("Brand {0} does not exist.").format(brand), frappe.DoesNotExistError)
	item.brand = copy.for_all["brand"] = brand or None


def write_recommended(item, products, copy):
	"""`products` in the seller's order. One already picked keeps the page it was picked by."""
	configurator = get_configurator(item.name)
	if not configurator:
		return None
	wanted = list(dict.fromkeys(cstr(product) for product in check_rows(products) if product))
	if item.name in wanted:
		frappe.throw(_("A product cannot recommend itself."))
	page_of = get_pages_to_show(wanted, get_picked_pages(configurator))
	if missing := [product for product in wanted if product not in page_of]:
		frappe.throw(_("This product does not exist: {0}").format(missing[0]), frappe.DoesNotExistError)

	def save():
		sheet = frappe.get_doc(CONFIGURATOR, configurator)
		sheet.set("recommended_items", [{"item_variant": page_of[product]} for product in wanted])
		sheet.save()
		copy.tables["recommended_items"] = describe_for_website_item(wanted)

	return save


def get_pages_to_show(products: list, picked: list) -> dict[str, str]:
	"""{product: the page that stands for it}: the one already picked, else its first one online, else its first."""
	if not products:
		return {}
	pages = {}
	rows = frappe.get_all(
		PAGE,
		filters={"item_style": ["in", products]},
		fields=["name", "item_style"],
		order_by="is_published desc, creation asc, name asc",
	)
	for row in sorted(rows, key=lambda row: row.name not in picked):
		pages.setdefault(row.item_style, row.name)
	return pages


def describe_for_website_item(products: list) -> list[dict]:
	"""The rows of the Website Item's own « Recommended Items » table."""
	if not products or not website_items.has_website_items():
		return []
	fields = ["name", "item_code", "web_item_name", "route", "website_image", "thumbnail"]
	rows = {
		row.item_code: row
		for row in frappe.get_all("Website Item", filters={"item_code": ["in", products]}, fields=fields)
	}
	return [
		{
			"website_item": rows[product].name,
			"website_item_name": rows[product].web_item_name,
			"route": rows[product].route,
			"website_item_image": rows[product].website_image,
			"website_item_thumbnail": rows[product].thumbnail,
			"item_code": product,
		}
		for product in products
		if product in rows
	]


def write_only_picked(item, value, copy):
	configurator = get_configurator(item.name)
	if not configurator or not frappe.get_meta(CONFIGURATOR).has_field(ONLY_PICKED_FIELD):
		return None
	return lambda: frappe.db.set_value(CONFIGURATOR, configurator, ONLY_PICKED_FIELD, cint(bool(value)))


def write_featured(item, value, copy):
	"""A rank given in the ERP is kept while the product stays ahead; switched on here, it takes the first one."""
	if not ranking.is_ready():
		return None

	def save():
		pages = get_pages(item.name)
		if not pages:
			return
		ranks = frappe.get_all(PAGE, filters={"name": ["in", pages]}, pluck=ranking.FIELD)
		rank = max([1, *(cint(rank) for rank in ranks)]) if value else 0
		frappe.db.set_value(PAGE, {"name": ["in", pages]}, ranking.FIELD, rank)
		copy.values["ranking"] = rank

	return save


def search_products(
	search_text: str, left_out: str | None = None, with_specifications: bool = False
) -> list[dict]:
	"""Products to pick from, those online first: to recommend one, or to copy its specifications."""
	page, item = frappe.qb.DocType(PAGE), frappe.qb.DocType("Item")
	query = (
		frappe.qb.from_(page)
		.join(item)
		.on(item.name == page.item_style)
		.select(item.name)
		.where(item.disabled == 0)
		.groupby(item.name)
		.orderby(Max(page.is_published), order=Order.desc)
		.orderby(Max(page.modified), order=Order.desc)
		.limit(MAX_FOUND)
	)
	for word in cstr(search_text).split():
		query = query.where(item.name.like(f"%{word}%") | item.item_name.like(f"%{word}%"))
	if left_out:
		query = query.where(item.name != left_out)
	if with_specifications:
		rows = frappe.qb.DocType("Item Website Specification")
		described = frappe.qb.from_(rows).select(rows.parent).where(rows.parenttype == "Item")
		query = query.where(item.name.isin(described))
	products = query.run(pluck=True)
	page_of = get_pages_to_show(products, [])
	return describe_pages([page_of[product] for product in products if product in page_of])


def get_pages(item_template: str) -> list:
	return frappe.get_all(PAGE, filters={"item_style": item_template}, pluck="name")


def check_rows(rows, at_most: int = MAX_ROWS) -> list:
	rows = frappe.parse_json(rows) if isinstance(rows, str) else rows
	if not isinstance(rows, list):
		frappe.throw(_("Invalid list."))
	if len(rows) > at_most:
		frappe.throw(_("At most {0} rows.").format(at_most))
	return rows


# Each writes on the item before its one save; what it returns runs after it.
WRITERS = {
	"short_description": write_short_description,
	"specifications": write_specifications,
	"tabs": write_blocks("Tab"),
	"offers": write_blocks("Offer"),
	"videos": lambda item, rows, copy: set_blocks(item, "Video", product_media.as_blocks(check_rows(rows))),
	"recommended": write_recommended,
	"only_picked": write_only_picked,
	"featured": write_featured,
	"brand": write_brand,
	"google_pages": lambda item, rows, copy: product_google.write_pages(item, check_rows(rows), copy),
	"barcodes": lambda item, rows, copy: product_google.write_barcodes(
		item, check_rows(rows, MAX_SIZES), copy
	),
}


def save_shown_description(item, description: str) -> None:
	"""The text under the product goes back where it is read from: the page's long text when it has one, the item's own
	description otherwise (its documents print that one). Called before the item is saved."""
	if content.has_item_field(content.LONG_DESCRIPTION_FIELD) and item.get(content.LONG_DESCRIPTION_FIELD):
		item.set(content.LONG_DESCRIPTION_FIELD, description if content_is_there(cstr(description)) else None)
	else:
		item.description = description


def copy_shown_description(item) -> None:
	"""Called after the item is saved: its Website Items hold no other text than what the seller just wrote."""
	long_text = item.get(content.LONG_DESCRIPTION_FIELD)
	website_items.write_content(item.name, {"web_long_description": long_text or "", "website_content": ""})
	website_items.take_item_descriptions(item.name)
