# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe.query_builder import DocType

from commera import shop  # //// Neoffice — several shops (shop.py)
from commera.catalog.collection_products import get_first_collections, variant_in_categories
from commera.catalog.grid import get_product_list
from commera.loyalty.recommendations import (  # //// Neoffice
	get_cards_in_order,
	get_proposed_pages,
	shows_picks_only,
)
from commera.webshop_catalog import sold_units  # //// Neoffice


def get_recommended_products(product_variant, limit: int = 8) -> list:
	# //// Neoffice — the merchant's picks and nothing else, where they said so on the product's page.
	if shows_picks_only(product_variant.configurator):
		picked = get_proposed_pages(product_variant.configurator, limit)
		return get_cards_in_order(picked) if picked else []
	collection = get_first_collections([product_variant.configurator]).get(product_variant.configurator)
	variant = DocType("Style Attribute Variant")
	query = (
		frappe.qb.from_(variant)
		.select(variant.name)
		.where((variant.is_published == 1) & (variant.configurator != product_variant.configurator))
		.limit(limit)
	)
	# //// Neoffice — several shops: only what this shop sells is proposed.
	if (condition := shop.page_condition(variant)) is not None:
		query = query.where(condition)
	# //// Neoffice — nor a used unit already sold (webshop_catalog/sold_units.py).
	if (still_there := sold_units.page_is_there(variant)) is not None:
		query = query.where(still_there)
	if collection:
		query = query.where(variant_in_categories(variant, [collection["name"]]))
	else:
		query = query.where(variant.item_group == product_variant.item_group)
	# //// Neoffice — the merchant's picks and what is bought with it come first, in order; with none, as upstream.
	# //// (Ported here from www/products/details.py when upstream moved get_recommended_products.)
	proposed = get_proposed_pages(product_variant.configurator, limit)
	if proposed:
		query = query.where(variant.name.notin(proposed))
	style_attribute_variants = (proposed + query.run(pluck=True))[:limit]
	if not style_attribute_variants:
		return []
	if proposed:  # //// Neoffice — their order is kept: the listing sorts its own way
		return get_cards_in_order(style_attribute_variants)
	return get_product_list(product_list=style_attribute_variants)
