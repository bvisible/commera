# //// Neoffice — added file (no upstream equivalent)
"""Each part of the webshop migration sits behind its own `site_config` key, off by default: a site that sets
none runs Commera exactly as upstream does. The migration tool itself answers to `commera_webshop_migration`."""

import frappe

KEYS = {
	"migration": "commera_webshop_migration",
	"slug_from_name": "commera_slug_from_name",
	"price_on_request": "commera_price_on_request",
	# //// Neoffice — a shop whose merchant switched the webshop's checkout off takes requests, not orders
	# //// (guest_gates.py); a shop the merchant put in maintenance answers 503 on every surface.
	"quote_mode": "commera_quote_mode",
	"maintenance": "commera_maintenance",
	"stock_group": "commera_stock_warehouse_group",
	"stock_uom_factor": "commera_stock_uom_factor",
	"stock_expired_batches": "commera_stock_expired_batches",
	"backorder": "commera_backorder",
	"descriptions": "commera_product_descriptions",
	"specifications": "commera_product_specifications",
	"videos": "commera_product_videos",
	"tabs": "commera_product_tabs",
	"offers": "commera_product_offers",
	"trust_items": "commera_trust_items",
	"ranking": "commera_product_ranking",
	"image_alt": "commera_image_alt",
	"image_focus": "commera_image_focus",
	"category_slideshow": "commera_category_slideshow",
	"categories_page": "commera_categories_page",
	"second_hand": "commera_second_hand",
	"builder_blocks": "commera_builder_blocks",
	"stock_filter": "commera_stock_filter",
	"brand_pages": "commera_brand_pages",
	"website_item_sync": "commera_website_item_sync",
	"builder_header": "commera_builder_header",
	"listed_addresses": "commera_listed_addresses",
	"theme_translations": "commera_theme_translations",
	"category_tree": "commera_category_tree",
	"tag_facet": "commera_tag_facet",
	"swiss_address": "commera_swiss_address",
	"address_book": "commera_address_book",
	"order_export": "commera_order_export",
	"occasions": "commera_occasions",
	"promotion_rules": "commera_promotion_rules",
}

# The keys a shopper read carries only while a part is switched on (NotRequired in `commera/sdk/types.py`):
# with every part off, an answer has none of them.
SWITCHED_ANSWER_KEYS = frozenset(
	{
		"backorder",
		"condition",
		"contact",
		"content",
		"house_number",
		"image_alts",
		"image_position",
		"price_on_request",
		"prices_hidden",  # //// Neoffice — a visitor's read of a shop that hides its prices (guest_gates.py)
		"quote_mode",  # //// Neoffice — a shop that takes quote requests
		"promotion",
		"slides",
		"street_line",
		"trust",
	}
)


def is_on(name: str) -> bool:
	"""Whether the site in hand has switched the named part on. A site with no `conf` has nothing on."""
	conf = getattr(frappe.local, "conf", None)
	return bool(conf and conf.get(KEYS[name]))


def get_active_names() -> list[str]:
	return [name for name in KEYS if is_on(name)]
