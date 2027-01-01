# //// Neoffice — added file (no upstream equivalent)
"""The one door to what only the shop says of a product (texts, films, tabs, offers, price on request, Google): it is on
its Website Item, never on the Item (item_fields.py). A site without that type says none of it, and refuses to write it."""

import frappe
from bs4 import BeautifulSoup
from frappe.query_builder.functions import Coalesce
from frappe.utils import cint, create_batch, cstr, strip_html

from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.storefront.cache import bump_catalog
from commera.webshop_catalog import website_items

WEBSITE_ITEM = "Website Item"

SHORT_TEXT, LONG_TEXT, OTHER_LONG_TEXT = "short_description", "web_long_description", "website_content"
OTHER_VIDEO = "neoffice_video_url"
SPECIFICATIONS, VIDEOS, TABS, OFFERS = "website_specifications", "videos", "tabs", "offers"
CONDITION_POINTS = "condition_points"
TABLES = (SPECIFICATIONS, VIDEOS, TABS, OFFERS, CONDITION_POINTS)
PRICE_ON_REQUEST, BACKORDER = "price_on_request", "on_backorder"
KEPT_OUT_OF_GOOGLE, GOOGLE_CATEGORY = "exclude_from_google_shopping", "google_product_category"
# New or used, how much, of which new item and what is worn: said of each unit (condition.py).
CONDITION, NEW = "item_condition", "New"
CONDITION_FIELDS = (CONDITION, "condition_grade", "condition_of_item", "condition_details")
# Said size by size: a size without a sheet of its own says what its model's says.
SIZE_FIELDS = (PRICE_ON_REQUEST, BACKORDER, KEPT_OUT_OF_GOOGLE, GOOGLE_CATEGORY)


def has_field(fieldname: str) -> bool:
	return website_items.has_website_items() and bool(frappe.get_meta(WEBSITE_ITEM).has_field(fieldname))


def has_text(html: str | None) -> bool:
	"""False for the markup of an empty editor, which would hide the item's description."""
	html = html or ""
	return bool(strip_html(html).strip()) or any(tag in html for tag in ("<img", "<video", "<iframe"))


def as_read(html: str | None) -> str:
	"""A rich text as its reader sees it, to compare two: an editor sets the ERP's plain words between tags, and cuts lines
	its own way. A list, a word in bold, a link or a picture stays a difference. Empty when there is nothing to read."""
	if not has_text(html):
		return ""
	soup = BeautifulSoup(html, "html.parser")
	for tag in soup.find_all(["script", "style"]):
		tag.decompose()
	for tag in soup.find_all(True):
		if tag.name in ("p", "div", "span", "br"):
			tag.insert_before(" ")
			tag.insert_after(" ")
			tag.unwrap()
		else:
			tag.attrs = {name: value for name, value in tag.attrs.items() if name in ("src", "href")}
	return " ".join(str(soup).split())


# Reading


def read_rows(item_codes, fields=()) -> dict[str, frappe._dict]:
	"""{item: its own sheet's `fields`}, for the items that have a sheet; a field the site lacks is left out."""
	rows = {}
	if not website_items.has_website_items():
		return rows
	meta = frappe.get_meta(WEBSITE_ITEM)
	known = [field for field in ("published", *fields) if meta.has_field(field)]
	for chunk in create_batch(list({code for code in item_codes if code}), IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			WEBSITE_ITEM,
			filters={"item_code": ["in", chunk]},
			fields=["name", "item_code", *dict.fromkeys(known)],
			order_by="name desc",
		):
			rows[row.item_code] = row
	return rows


def read_sizes(item_codes, fields) -> dict[str, frappe._dict]:
	"""{size: `fields`} from its own sheet, else from its model's; an item neither speaks of is absent."""
	codes = list({code for code in item_codes if code})
	rows = read_rows(codes, fields)
	models = {}
	for chunk in create_batch([code for code in codes if code not in rows], IN_CLAUSE_CHUNK_SIZE):
		filters = {"name": ["in", chunk], "variant_of": ["is", "set"]}
		models.update(frappe.get_all("Item", filters=filters, fields=["name", "variant_of"], as_list=True))
	of_models = read_rows(models.values(), fields) if models else {}
	return rows | {code: of_models[model] for code, model in models.items() if model in of_models}


def get_ticked(item_codes, fieldname: str) -> set[str]:
	"""The items among these for which the shop ticked `fieldname`."""
	return {code for code, row in read_sizes(item_codes, [fieldname]).items() if cint(row.get(fieldname))}


def get_ticked_query(fieldname: str):
	"""A query of every item for which the shop ticked `fieldname`, by the rule of `read_sizes`."""
	item, sheet = frappe.qb.DocType("Item").as_("ticked_item"), frappe.qb.DocType(WEBSITE_ITEM)
	own, model = sheet.as_("own_sheet"), sheet.as_("model_sheet")
	return (
		frappe.qb.from_(item)
		.left_join(own)
		.on(own.item_code == item.name)
		.left_join(model)
		.on(model.item_code == item.variant_of)
		.select(item.name)
		.where(Coalesce(own[fieldname], model[fieldname], 0) == 1)
	)


def read_products(products, fields=(), tables=()) -> dict[str, frappe._dict]:
	"""{product: `fields` and the rows of `tables`}. Each is the first one said by its own Website Item when published,
	then by its published variants', then by its own still offline: the webshop leaves a template's sheet empty."""
	products = list({code for code in products if code})
	sheets = {product: [] for product in products}
	models = {}
	for chunk in create_batch(products, IN_CLAUSE_CHUNK_SIZE):
		filters = {"variant_of": ["in", chunk]}
		models.update(frappe.get_all("Item", filters=filters, fields=["name", "variant_of"], as_list=True))
	rows = read_rows([*products, *models], fields)
	for code, row in sorted(rows.items(), key=lambda found: cstr(found[1].name)):
		if code in sheets:
			row.rank = 0 if cint(row.get("published")) else 2
			sheets[code].append(row)
		if cint(row.get("published")) and models.get(code) in sheets:
			sheets[models[code]].append(frappe._dict(row, rank=1))
	for of_product in sheets.values():
		of_product.sort(key=lambda row: row.rank)
	children = {
		table: read_table([row.name for found in sheets.values() for row in found], table) for table in tables
	}
	return {
		product: frappe._dict(
			{field: get_first_text(found, field) for field in fields}
			| {
				table: next(filter(None, (children[table].get(row.name) for row in found)), [])
				for table in tables
			}
		)
		for product, found in sheets.items()
	}


def get_first_text(sheets: list, fieldname: str) -> str:
	said = (cstr(row.get(fieldname)) for row in sheets)
	return next((text for text in said if has_text(text)), "")


def read_table(sheets: list, table: str) -> dict[str, list]:
	"""{sheet: its rows of `table`, in their order}."""
	found = {}
	if not sheets or not has_field(table):
		return found
	child = frappe.get_meta(WEBSITE_ITEM).get_field(table).options
	for chunk in create_batch(sheets, IN_CLAUSE_CHUNK_SIZE):
		filters = {"parent": ["in", chunk], "parenttype": WEBSITE_ITEM, "parentfield": table}
		for row in frappe.get_all(child, filters=filters, fields=["*"], order_by="idx asc"):
			found.setdefault(row.parent, []).append(row)
	return found


def get_long_texts(products) -> dict[str, str]:
	"""{product: the text its page shows in place of the item's description}, for those that have one."""
	return {
		product: text
		for product, said in read_products(products, [LONG_TEXT, OTHER_LONG_TEXT]).items()
		if (text := said[LONG_TEXT] or said[OTHER_LONG_TEXT])
	}


def get_products_with(table: str) -> list[str]:
	"""The items whose own sheet has rows in `table`."""
	if not has_field(table):
		return []
	sheet = frappe.qb.DocType(WEBSITE_ITEM)
	row = frappe.qb.DocType(frappe.get_meta(WEBSITE_ITEM).get_field(table).options)
	query = frappe.qb.from_(row).join(sheet).on(sheet.name == row.parent).select(sheet.item_code).distinct()
	return query.where((row.parenttype == WEBSITE_ITEM) & (row.parentfield == table)).run(pluck=True)


# Writing


def write_product(
	product: str, values: dict, tables: dict | None = None, for_all: dict | None = None
) -> None:
	"""`values` and `tables` are the product's; `for_all` is said by each of its sizes that has a sheet too."""
	said = {**values, **(tables or {}), **(for_all or {})}
	is_used = said.get(CONDITION) not in (None, "", NEW)
	if is_used or any(said.get(field) for field in (SHORT_TEXT, LONG_TEXT, *SIZE_FIELDS, *TABLES)):
		ensure_sheet(product)
	website_items.write_content(product, values, tables, for_all)
	refresh(product)


def write_item(item_code: str, values: dict) -> bool:
	"""Write on the sheet of this item alone; whether it changed something."""
	said = read_sizes([item_code], list(values)).get(item_code, {})
	if all(cstr(said.get(field) or "") == cstr(value or "") for field, value in values.items()):
		return False
	website_items.write_values([ensure_sheet(item_code)], values)
	refresh(website_items.get_product_code(item_code))
	return True


def ensure_sheet(item_code: str) -> str:
	"""The Website Item of this item, made when it has none: online only if a published page sells it."""
	frappe.get_meta(WEBSITE_ITEM)  # says that the type is missing, where a plain read would only fail
	if name := get_sheet(item_code):
		return name
	# Who may write the product may give it its Website Item: the caller has checked the right on the item.
	website_items.ensure_website_items(website_items.get_product_code(item_code))
	return get_sheet(item_code)


def get_sheet(item_code: str) -> str | None:
	return frappe.db.get_value(WEBSITE_ITEM, {"item_code": item_code}, order_by="name asc")


def refresh(product: str) -> None:
	"""The cached pages and the search follow what the sheet says now."""
	bump_catalog()
	website_items.refresh_pages(
		frappe.get_all(website_items.PAGE, filters={"item_style": product}, pluck="name")
	)


def take_from_model(doc, method=None) -> None:
	"""before_insert of a Website Item: a size that had none followed its model's choices, and goes on."""
	model = doc.item_code and frappe.db.get_value("Item", doc.item_code, "variant_of")
	fields = (*SIZE_FIELDS, *CONDITION_FIELDS)
	if not model or not (said := read_rows([model], fields).get(model)):
		return
	for field in fields:
		# Frappe fills a new sheet with « New », the first of the list: nobody said it.
		if said.get(field) and (not doc.get(field) or (field == CONDITION and doc.get(field) == NEW)):
			doc.set(field, said[field])
