import frappe
from frappe.utils.nestedset import get_root_of  # //// Neoffice — see execute

from commera.catalog.collection_products import (
	COLLECTIONS_FIELD,
	PRODUCT_COLLECTION,
	add_to_store_collections,
)


def execute():
	# //// Neoffice — a site with no category tree yet (the setup wizard has not run) has nothing to file, and the
	# //// parent made here would become the root: ERPNext would then never add its own "All Item Groups".
	if not get_root_of("Item Group"):
		return
	add_to_store_collections(get_product_item_groups())


def get_product_item_groups() -> list[str]:
	variant = frappe.qb.DocType("Style Attribute Variant")
	row = frappe.qb.DocType(PRODUCT_COLLECTION)
	configurator = frappe.qb.DocType("Style Attribute Configurator")
	variant_groups = (
		frappe.qb.from_(variant).select(variant.item_group).distinct().where(variant.item_group.notnull())
	).run(pluck=True)
	product_groups = (
		frappe.qb.from_(row)
		.join(configurator)
		.on(configurator.item_template == row.parent)
		.select(row.item_group)
		.distinct()
		.where((row.parenttype == "Item") & (row.parentfield == COLLECTIONS_FIELD))
	).run(pluck=True)
	return [item_group for item_group in dict.fromkeys([*variant_groups, *product_groups]) if item_group]
