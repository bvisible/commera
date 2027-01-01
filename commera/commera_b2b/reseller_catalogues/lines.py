# //// Neoffice — added file (no upstream equivalent). The products of a catalogue, read once for all its forms.
"""The PDF, the files and the feeds read their products here, through the batch of the shop's own Google feed: one price and one
text everywhere. What the reseller pays is on an item only when the file asked for it."""

import frappe
from frappe import _
from frappe.utils import create_batch, cstr

from commera.catalog.base_prices import get_sales_units
from commera.catalog.option_rules import DEFAULT_OPTION_ATTRIBUTE, DEFAULT_SIZE_VALUE
from commera.commera_b2b.partner_api.quantity import levels
from commera.commera_b2b.reseller_catalogues import choice
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.discovery.merchant_feed import BATCH_SIZE, get_product_link, plain_text
from commera.localization import theme_content
from commera.merchant_feed_shop import ShopBatch
from commera.platform.store_config import get_ecommerce_warehouse
from commera.sdk import catalog
from commera.webshop_catalog.product_page import get_barcodes, get_manufacturer_codes

MAX_LINES = 5000
MAX_TEXT = 2000
SELLING, COST, BOTH, NO_PRICE = "selling", "cost", "both", "none"
PRICES = (SELLING, COST, BOTH, NO_PRICE)
CONDITIONS = {"Second-hand": "used", "Refurbished": "refurbished"}


def count_lines(pages) -> int:
	"""How many sizes these products are for sale in: the lines of a file."""
	codes = [page.name for page in pages]
	total = 0
	for names in create_batch(codes, 500):
		total += frappe.db.count(
			"Color Size Item", {"parenttype": "Style Attribute Variant", "parent": ["in", names]}
		)
	return total


def read_products(
	pages, pricing: Pricing, prices: str = SELLING, progress=None, stock: bool = True
) -> list[dict]:
	"""Each page of `pages` (choice.read) with its items for sale. A page none of whose items can be sold is left out."""
	products, warehouse = [], get_ecommerce_warehouse()
	categories = choice.get_labels({page.item_group for page in pages})
	brands = theme_content.get_labels("Brand", list({page.brand for page in pages if page.brand}))
	done = 0
	for part in create_batch(pages, BATCH_SIZE):
		batch = ShopBatch(part, pricing.lists, warehouse)
		codes = [size["item_code"] for sizes in batch.sizes.values() for size in sizes if size["item_code"]]
		read = {
			"costs": pricing.read(codes) if prices != NO_PRICE else {},
			"barcodes": get_barcodes(codes) if codes else {},
			"references": get_manufacturer_codes(codes) if codes else {},
			"units": get_units(codes),
			"stock": levels(codes) if stock else {},
			"categories": categories,
			"brands": brands,
		}
		for page in batch.products:
			if product := make_product(page, batch, pricing, prices, read):
				products.append(product)
		done += len(part)
		if progress:
			progress(done, len(pages))
	return products


def get_units(codes: list[str]) -> dict[str, str]:
	"""The unit a price buys one of."""
	if not codes:
		return {}
	units = dict(
		frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "stock_uom"], as_list=True)
	)
	return {**units, **get_sales_units(codes)}


def make_product(page, batch: ShopBatch, pricing: Pricing, prices: str, read: dict) -> dict | None:
	sizes = [size for size in batch.sizes.get(page.name, []) if size["item_code"] in batch.items]
	if not sizes:
		return None
	style = batch.items[page.item_style]
	content = batch.content[page.name]
	title = content["display_name"] or cstr(style.item_name)
	text = plain_text(content["description"])
	shows_size = len(sizes) > 1 or sizes[0]["size"] != DEFAULT_SIZE_VALUE
	colour = catalog.get_option_color(page.attribute_value) if page.attribute_value else None
	axis = batch.axes.get(page.configurator)
	named_axis = axis and axis != DEFAULT_OPTION_ATTRIBUTE
	items = [make_item(page, size, batch, pricing, prices, read, shows_size) for size in sizes]
	return {
		"name": page.name,
		"style": page.item_style,
		"model": page.configurator or page.name,
		"model_title": cstr(catalog.translate_term(style.item_name)) or title,
		"title": title,
		"reference": items[0]["code"] if len(items) == 1 else page.item_style,
		"text": "" if text in (title, page.item_style, plain_text(style.item_name)) else text[:MAX_TEXT],
		"brand": read["brands"].get(page.brand, page.brand) or "",
		"item_group": page.item_group,
		"category_label": read["categories"].get(page.item_group, page.item_group) or "",
		"option": (catalog.translate_term(axis), colour) if named_axis and colour else None,
		"images": batch.images.get(page.name, []),
		"route": page.route,
		"url": get_product_link(page.route, "", 1),
		"items": items,
		"price": min((item["selling"] for item in items if item.get("selling") is not None), default=None),
		"price_varies": len({item.get("selling") for item in items}) > 1,
	}


def make_item(page, size, batch, pricing, prices, read, shows_size) -> dict:
	code = size["item_code"]
	item = {
		"code": code,
		"size": catalog.translate_term(size["size"]) if shows_size else "",
		"barcode": read["barcodes"].get(code, ""),
		"manufacturer_code": read["references"].get(code, ""),
		"unit": _(read["units"].get(code)) if read["units"].get(code) else "",
		"url": get_product_link(page.route, size["size"], len(batch.sizes[page.name])),
		"condition": CONDITIONS.get(batch.items[code].get("condition"), "new"),
	}
	if read["stock"]:
		item["availability"] = read["stock"][code].availability
	if prices != NO_PRICE:
		cost, rate = read["costs"][code]
		priced = pricing.sell(page, cost, rate)
		item["vat_rate"] = rate
		if prices in (SELLING, BOTH):
			item["selling"] = priced["selling"]
		if prices in (COST, BOTH):
			item["cost"] = cost
	return item


def refuse_too_many(pages) -> None:
	if count_lines(pages) > MAX_LINES:
		raise Refused("too_many_lines", MAX_LINES)
