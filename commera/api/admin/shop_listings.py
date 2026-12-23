# //// Neoffice — added file (no upstream equivalent)
"""The products of each shop: where one is sold and at what price, and several put in or taken out at once."""

import frappe
from frappe import _
from frappe.utils import cstr

from commera import shop_catalogue
from commera.api.admin.shops import check_read, check_write, read_json, require_theme
from commera.localization.market_prices import MarketPrices
from commera.webshop_catalog.storefront import get_on_request_item_codes

MAX_PRODUCTS = 500


def read_products(item_codes) -> list:
	"""The products named, once each; the size of a product stands for the product."""
	codes = list(dict.fromkeys(cstr(code) for code in read_json(item_codes, list) if code))
	if not codes:
		frappe.throw(_("Choose at least one product."))
	if len(codes) > MAX_PRODUCTS:
		frappe.throw(_("Choose at most {0} products at a time.").format(MAX_PRODUCTS))
	rows = frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "variant_of"])
	products = {row.name: row.variant_of or row.name for row in rows}
	if missing := [code for code in codes if code not in products]:
		frappe.throw(_("This product does not exist: {0}").format(missing[0]), frappe.DoesNotExistError)
	return list(dict.fromkeys(products[code] for code in codes))


def read_shops(shops) -> set:
	names = {cstr(name) for name in read_json(shops, list)}
	if names - {row.name for row in shop_catalogue.get_shops()}:
		frappe.throw(_("This shop does not exist."), frappe.DoesNotExistError)
	return names


def get_sizes(product: str) -> list:
	pages = frappe.get_all("Style Attribute Variant", filters={"item_style": product}, pluck="name")
	sizes = frappe.get_all(
		"Color Size Item",
		filters={"parenttype": "Style Attribute Variant", "parent": ["in", pages or [""]]},
		pluck="item_code",
	)
	return list({cstr(code) for code in sizes if code})


def get_price(codes: list, prices: MarketPrices) -> float | None:
	"""The lowest price of these sizes in the lists of one shop; None when it prices none of them."""
	sale, compare_at = prices.get_base_rates(codes)
	found = [prices.price(sale.get(code), compare_at.get(code)) for code in codes]
	return min((price for price in found if price is not None), default=None)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_product_shops(item_code: str) -> dict:
	check_read()
	require_theme()
	product = read_products([item_code])[0]
	shops = shop_catalogue.get_shops()
	sold_in = shop_catalogue.get_sold_in([product], shops)[product]
	store = MarketPrices.of(None)
	sizes = get_sizes(product)
	# On request, no shop shows a price: the card says so instead of « No price ».
	on_request = bool(sizes) and len(get_on_request_item_codes(sizes)) == len(sizes)
	rows = []
	for shop in shops:
		listed = shop.name in sold_in
		# The main site keeps the store's lists, whatever its profile says (shop.get_price_list).
		prices = store if shop.is_default else store.for_shop(shop.price_list)
		label = _("Public price") if prices is store else prices.sale_price_list
		rows.append(
			{
				"shop": shop.name,
				"title": shop.title,
				"domain": shop.primary_domain,
				"listed": listed,
				"price": get_price(sizes, prices) if listed else None,
				"currency": prices.currency,
				"price_label": label if listed else None,
			}
		)
	return {
		"item_code": product,
		"listed_in": len(sold_in),
		"of": len(shops),
		"price_on_request": on_request,
		"shops": rows,
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_shop_listing_status(item_codes: list | str) -> dict:
	"""For each shop, how many of the chosen products it sells already."""
	check_read()
	require_theme()
	shops = shop_catalogue.get_shops()
	sold = shop_catalogue.get_sold_in(read_products(item_codes), shops)
	return {
		"selected": len(sold),
		"shops": [
			{
				"shop": shop.name,
				"title": shop.title,
				"already_in": sum(shop.name in names for names in sold.values()),
			}
			for shop in shops
		],
	}


@frappe.whitelist(methods=["POST"])
def set_product_shops(item_code: str, shops: list | str) -> dict:
	check_write()
	require_theme()
	product = read_products([item_code])[0]
	shop_catalogue.write_shops({product: read_shops(shops)})
	return get_product_shops(product)


@frappe.whitelist(methods=["POST"])
def add_products_to_shops(item_codes: list | str, shops: list | str) -> dict:
	return change_shops(item_codes, shops, set.union)


@frappe.whitelist(methods=["POST"])
def remove_products_from_shops(item_codes: list | str, shops: list | str) -> dict:
	return change_shops(item_codes, shops, set.difference)


def change_shops(item_codes, shops, change) -> dict:
	check_write()
	require_theme()
	names = read_shops(shops)
	if not names:
		frappe.throw(_("Choose at least one shop."))
	products = read_products(item_codes)
	sold = shop_catalogue.get_sold_in(products)
	changed = shop_catalogue.write_shops({product: change(sold[product], names) for product in products})
	return {"changed": len(changed), "unchanged": len(products) - len(changed), "shops": sorted(names)}
