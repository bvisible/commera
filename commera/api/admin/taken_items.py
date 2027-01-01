# //// Neoffice — added file (no upstream equivalent)
"""What « Add product » shows once items were taken from the ERP: each product, and what it lacks before it goes online."""

import frappe
from frappe import _

from commera.catalog.pricing import get_selling_rates
from commera.catalog.publish import PRODUCT_DOCTYPE, get_product_titles
from commera.catalog.variants import get_ecommerce_stock
from commera.importers.erpnext_items import LOG_DOCTYPE
from commera.platform.db import get_rows
from commera.webshop_catalog.storefront import find_unpriced_sizes


@frappe.whitelist()
@frappe.read_only()
def get_added_products(log: str) -> list[dict]:
	"""The products of one import, in its order. Said before the merchant puts them online: upstream says why a product
	stayed behind only once « Publish all » was pressed."""
	frappe.has_permission("Item", "create", throw=True)
	if not frappe.db.exists(LOG_DOCTYPE, log):
		frappe.throw(_("No such import."), frappe.DoesNotExistError)

	configurators = frappe.get_all(
		"Style Attribute Configurator Log Table",
		filters={"parent": log, "parenttype": LOG_DOCTYPE},
		pluck="style_attribute_configurator",
		order_by="idx asc",
	)
	variants_by_configurator = get_rows(
		PRODUCT_DOCTYPE, "configurator", configurators, ["name", "item_style", "is_published"]
	)
	names = [row.name for rows in variants_by_configurator.values() for row in rows]
	in_variants = {"parenttype": PRODUCT_DOCTYPE}
	sizes = get_rows("Color Size Item", "parent", names, ["item_code"], filters=in_variants)
	images = get_rows("Website Slideshow Item", "parent", names, ["image"], filters=in_variants)

	item_codes = [row.item_code for rows in sizes.values() for row in rows]
	rates = get_selling_rates(item_codes)
	stock = get_ecommerce_stock(item_codes)
	unpriced = find_unpriced_sizes(item_codes)
	titles = get_product_titles([rows[0].item_style for rows in variants_by_configurator.values()])

	products = []
	for configurator in configurators:
		if not (variants := variants_by_configurator.get(configurator)):
			continue
		codes = [row.item_code for variant in variants for row in sizes.get(variant.name, [])]
		prices = [rates[code] for code in codes if rates.get(code)]
		is_online = any(variant.is_published for variant in variants)
		needs_price = any(code in unpriced for code in codes)
		products.append(
			{
				"item_template": variants[0].item_style,
				"title": titles.get(variants[0].item_style, variants[0].item_style),
				"image": next(
					(row.image for variant in variants for row in images.get(variant.name, []) if row.image),
					None,
				),
				"price": min(prices) if prices else None,
				"stock": sum(stock.get(code, 0) for code in codes),
				"is_online": is_online,
				"needs_price": needs_price,
				"is_ready": not is_online
				and not needs_price
				and all(sizes.get(variant.name) for variant in variants),
			}
		)
	return products
