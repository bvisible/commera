# //// Neoffice — added file (no upstream equivalent). What a key reads of the catalogue, and at which price.
"""What a key reads of the catalogue, at which price: the items the access's shop sells (shop.page_condition), read in that
shop's request, priced on THIS customer's lists (MarketPrices.for_buyer), never the shop's public price."""

from contextlib import contextmanager

import frappe
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count, Max, Min
from frappe.utils import cint, flt, strip_html_tags
from frappe.utils.nestedset import get_descendants_of
from pypika.terms import Function

from commera import closure, shop
from commera.catalog.base_prices import get_sales_units
from commera.commera_b2b.partner_api.access import ApiError
from commera.localization.market_prices import MarketPrices
from commera.search.spellings import holds
from commera.webshop_catalog import sold_units

PAGE = "Style Attribute Variant"
ROW = "Color Size Item"
DESCRIPTION_LIMIT = 2000


class Greatest(Function):
	def __init__(self, *terms):
		super().__init__("GREATEST", *terms)


@contextmanager
def in_shop(name: str | None):
	"""Make this request the one of the shop `name` (the main shop when empty) until the block ends."""
	saved = {key: getattr(frappe.local, key, None) for key in ("website_profile", "website_profile_doc")}
	try:
		profile = None
		wanted = name or shop.get_default_name()
		if wanted and shop.has_profiles():
			profile = frappe.db.get_value("Website Profile", wanted, "*", as_dict=True)
		frappe.local.website_profile = profile["name"] if profile else None
		frappe.local.website_profile_doc = frappe._dict(profile) if profile else None
		yield
	finally:
		for key, value in saved.items():
			setattr(frappe.local, key, value)


def refuse_while_closed(access):
	"""A shop closed for now shows no product to a partner and takes no order; those sent before go on being read."""
	with in_shop(access.shop):
		if closure.find():
			raise shop_closed()


def shop_closed() -> ApiError:
	wait = {"Retry-After": str(closure.get_words()["retry_after"])}
	return ApiError(503, "shop_closed", "The shop is closed for now.", wait)


def sold(filters: dict):
	"""The query of the items the shop sells that match `filters`: (query, page, row, item)."""
	page, row, item = DocType(PAGE), DocType(ROW), DocType("Item")
	query = (
		frappe.qb.from_(row)
		.join(page)
		.on((row.parent == page.name) & (row.parenttype == PAGE))
		.join(item)
		.on(item.name == row.item_code)
		.where((page.is_published == 1) & (item.disabled == 0))
	)
	if (condition := shop.page_condition(page)) is not None:
		query = query.where(condition)
	if (still_there := sold_units.page_is_there(page)) is not None:
		query = query.where(still_there)
	if filters.get("brand"):
		query = query.where(item.brand == filters["brand"])
	if filters.get("model"):
		query = query.where(item.variant_of == filters["model"])
	if filters.get("code"):
		query = query.where(row.item_code == filters["code"])
	if filters.get("item_group"):
		group = filters["item_group"]
		groups = [group]
		if frappe.db.exists("Item Group", group):  # a name that is none lists nothing
			groups += get_descendants_of("Item Group", group, ignore_permissions=True)
		# the category the product shows: the page's own, else its item's
		query = query.where(
			page.item_group.isin(groups)
			| ((page.item_group.isnull() | (page.item_group == "")) & item.item_group.isin(groups))
		)
	if filters.get("search"):
		typed = filters["search"]
		query = query.where(
			holds(item.item_name, typed) | holds(row.item_code, typed) | holds(item.brand, typed)
		)
	if filters.get("modified_since"):
		query = query.where(Greatest(item.modified, page.modified) > filters["modified_since"])
	return query, page, row, item


def find(filters: dict, page: int, size: int) -> tuple[int, list]:
	"""(how many products match, one page of them as (code, page name, modified), the oldest change first)."""
	query, page_table, row, item = sold(filters)
	total = query.select(Count(row.item_code).distinct()).run()[0][0]
	moment = Max(Greatest(item.modified, page_table.modified))
	found = (
		query.select(row.item_code, Min(page_table.name), moment)
		.groupby(row.item_code)
		.orderby(moment)
		.orderby(row.item_code)
		.limit(size)
		.offset((page - 1) * size)
		.run()
	)
	return cint(total), found


def site_url(path: str) -> str:
	domain = (shop.get_profile() or {}).get("primary_domain")
	base = f"https://{domain}" if domain else frappe.utils.get_url()
	return f"{base}/{str(path).lstrip('/')}"


def absolute(file_url: str | None) -> str | None:
	if not file_url:
		return None
	return file_url if file_url.startswith(("http://", "https://")) else site_url(file_url)


def read(found: list, detail: bool = False) -> dict:
	"""{code: what the catalogue says of it} for the rows `find` returned, without stock and without price."""
	codes = [code for code, _page, _modified in found]
	if not codes:
		return {}
	pages = [name for _code, name, _modified in found]
	items = {
		item.name: item
		for item in frappe.get_all(
			"Item",
			filters={"name": ["in", codes]},
			fields=[
				"name",
				"item_name",
				"brand",
				"variant_of",
				"item_group",
				"stock_uom",
				"image",
				"description",
			],
		)
	}
	of_page = {
		page.name: page
		for page in frappe.get_all(
			PAGE,
			filters={"name": ["in", pages]},
			fields=["name", "route", "item_group", "attribute_name", "attribute_value"],
		)
	}
	sizes = {
		(row.parent, row.item_code): row.size
		for row in frappe.get_all(
			ROW, filters={"parent": ["in", pages], "parenttype": PAGE}, fields=["parent", "item_code", "size"]
		)
	}
	pictures = {}
	for picture in frappe.get_all(
		"Website Slideshow Item",
		filters={"parent": ["in", pages], "parenttype": PAGE},
		fields=["parent", "image"],
		order_by="parent, idx",
	):
		pictures.setdefault(picture.parent, []).append(absolute(picture.image))
	units = get_sales_units(codes)
	products = {}
	for code, page_name, modified in found:
		item, page = items.get(code), of_page.get(page_name)
		if not item or not page:
			continue
		attributes = {}
		if page.attribute_name and page.attribute_value:
			attributes[page.attribute_name] = page.attribute_value
		if size := sizes.get((page_name, code)):
			attributes["Size"] = size
		images = [url for url in pictures.get(page_name, []) if url] or (
			[absolute(item.image)] if item.image else []
		)
		product = {
			"code": code,
			"model": item.variant_of or None,
			"name": item.item_name,
			"brand": item.brand or None,
			"category": page.item_group or item.item_group or None,
			"unit": units.get(code) or item.stock_uom or None,
			"attributes": attributes,
			"image": images[0] if images else None,
			"url": site_url(page.route) if page.route else None,
			"modified": modified,
		}
		if detail:
			product["description"] = (
				strip_html_tags(item.description or "")[:DESCRIPTION_LIMIT].strip() or None
			)
			product["images"] = images
		products[code] = product
	return products


def prices_for(customer: str, shop_name: str | None, codes: list[str]) -> tuple[dict, str]:
	"""({code: the price on this customer's own list, None where no list prices it}, its currency): the order of lists
	of the shop's own cart (MarketPrices.for_buyer), read for this customer in the shop of the access."""
	lists = MarketPrices.of(None).for_buyer(
		frappe.get_cached_doc("Customer", customer), shop.get_price_list(), shop_name or None
	)
	sale, compare_at = lists.get_shown_rates(codes)
	return {code: lists.price(sale.get(code), compare_at.get(code)) for code in codes}, lists.currency
