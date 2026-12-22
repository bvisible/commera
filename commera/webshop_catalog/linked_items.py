# //// Neoffice — added file (no upstream equivalent)
"""What a product page says of another item: the parts of a bundle, the other units of a used product, the new one.

A buyer reads of it what its own page would tell them: the page of their shop, and the price they pay there."""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils import cstr, flt

from commera import shop
from commera.sdk import format as formats
from commera.sdk.catalog import read_items
from commera.sdk.lines import LineProducts
from commera.webshop_catalog.website_items import get_variants_off_sale

PICTURE_WIDTH = 160


def read_linked_items(item_codes) -> dict[str, dict]:
	"""{item code: title, variant_title, url, picture, price, available}. An item this shop does not sell on a page of
	its own has its name alone: no way to it, no price."""
	codes = list(dict.fromkeys(cstr(code) for code in item_codes if code))
	if not codes:
		return {}
	items = read_items(codes)
	off_sale = get_variants_off_sale(codes) | shop.get_unsold_items(codes)
	pages = LineProducts(codes).get_cart_products()
	return {
		code: describe_linked_item(item, None if code in off_sale else pages.get(code))
		for code, item in items.items()
	}


def describe_linked_item(item: dict, page: dict | None) -> dict:
	if not page:
		return {
			"title": _(item["title"]) if item["title"] else item["item_code"],
			"variant_title": "",
			"url": None,
			"picture": None,
			"price": None,
			"available": False,
		}
	address = formats.product_url(page["handle"])
	if page["variant_title"]:
		address = f"{address}?{urlencode({'variant': item['item_code']})}"
	return {
		"title": page["title"] or item["title"],
		"variant_title": page["variant_title"],
		"url": address,
		"picture": formats.image_url(page["image"], PICTURE_WIDTH) if page["image"] else None,
		"price": item["price"] or None,  # nothing is sold at zero: it has no price yet
		"available": bool(item["unlimited"]) or flt(item["available_qty"]) > 0,
	}


def get_codes_to_sell(item_code: str) -> list[str]:
	"""The item itself, or the variants of a template: a template has neither a price nor a stock."""
	if not frappe.get_cached_value("Item", item_code, "has_variants"):
		return [item_code]
	return frappe.get_all(
		"Item", filters={"variant_of": item_code, "disabled": 0}, pluck="name", order_by="name"
	)
