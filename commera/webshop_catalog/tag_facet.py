# //// Neoffice — added file (no upstream equivalent)
"""The shop list's tags (étiquettes) facet. A product page carries the tags of its own record, of its Item,
of the Item of one of its sizes and of its Website Item; a visitor keeps the pages that carry any of the chosen."""

import frappe
from frappe.query_builder import DocType

from commera.storefront_cache import get_or_compute
from commera.webshop_catalog.keys import is_on

TAG_LINK = "Tag Link"
TAG_LIMIT = 50
CACHE_DOMAINS = ("catalog", "prices", "stock", "discounts", "shop")
CACHE_SECONDS = 300


def is_ready() -> bool:
	return is_on("tag_facet")


def is_asked(filters) -> bool:
	"""Whether this listing is narrowed to some tags: asked by the shopper, and switched on."""
	return bool(filters and filters.get("tags")) and is_ready()


def has_website_items() -> bool:
	return frappe.db.table_exists("Website Item") and frappe.db.has_column("Website Item", "item_code")


def variant_has_tags(variant, tags: list[str]):
	"""The criterion on `Style Attribute Variant`: carries any of `tags` on itself, its Item, a size or its Website Item."""
	link = DocType(TAG_LINK)
	own = (
		frappe.qb.from_(link)
		.select(link.document_name)
		.where((link.document_type == "Style Attribute Variant") & link.tag.isin(tags))
	)
	of_item = (
		frappe.qb.from_(link)
		.select(link.document_name)
		.where((link.document_type == "Item") & link.tag.isin(tags))
	)
	size = DocType("Color Size Item")
	of_sizes = (
		frappe.qb.from_(size)
		.inner_join(link)
		.on((link.document_type == "Item") & (link.document_name == size.item_code))
		.select(size.parent)
		.where((size.parenttype == "Style Attribute Variant") & link.tag.isin(tags))
	)
	criterion = variant.name.isin(own) | variant.item_style.isin(of_item) | variant.name.isin(of_sizes)
	if has_website_items():
		website_item = DocType("Website Item")
		listed = (
			frappe.qb.from_(website_item)
			.inner_join(link)
			.on((link.document_type == "Website Item") & (link.document_name == website_item.name))
			.select(website_item.item_code)
			.where(link.tag.isin(tags))
		)
		criterion = criterion | variant.item_style.isin(listed)
	return criterion


def get_tag_rows(filters: dict) -> list[tuple[str, str]]:
	"""(tag, product) for every tag the visible products carry, under every filter but the tags."""
	from commera.utils import get_product_base_query

	narrowed = {key: value for key, value in filters.items() if key != "tags"}
	variant, link = DocType("Style Attribute Variant"), DocType(TAG_LINK)
	rows = []
	for document_type, column in (("Style Attribute Variant", variant.name), ("Item", variant.item_style)):
		rows += (
			get_product_base_query(narrowed, join_sizes=False, join_item=False)
			.inner_join(link)
			.on((link.document_type == document_type) & (link.document_name == column))
			.select(link.tag, variant.name)
		).run()
	size = DocType("Color Size Item")
	rows += (
		get_product_base_query(narrowed, join_sizes=False, join_item=False)
		.inner_join(size)
		.on((size.parent == variant.name) & (size.parenttype == "Style Attribute Variant"))
		.inner_join(link)
		.on((link.document_type == "Item") & (link.document_name == size.item_code))
		.select(link.tag, variant.name)
	).run()
	if has_website_items():
		website_item = DocType("Website Item")
		rows += (
			get_product_base_query(narrowed, join_sizes=False, join_item=False)
			.inner_join(website_item)
			.on(website_item.item_code == variant.item_style)
			.inner_join(link)
			.on((link.document_type == "Website Item") & (link.document_name == website_item.name))
			.select(link.tag, variant.name)
		).run()
	return rows


def get_counts(filters: dict) -> dict[str, int]:
	"""{tag: the visible products that carry it}, a product counted once per tag whatever the source."""
	products_by_tag = {}
	for tag, product in get_tag_rows(filters):
		products_by_tag.setdefault(tag, set()).add(product)
	return {tag: len(products) for tag, products in products_by_tag.items()}


def shape(counts: dict[str, int]) -> list[dict]:
	"""The facet values: the most carried tags, at most `TAG_LIMIT`, in alphabetical order."""
	kept = sorted(counts.items(), key=lambda item: (-item[1], item[0]))[:TAG_LIMIT]
	return [{"value": tag, "count": count} for tag, count in sorted(kept)]


def get_facets(filters: dict) -> dict:
	"""`{"tags": [...]}` for the shop list, `{}` when the part is off or the list is a text search."""
	if not is_ready() or filters.get("search"):
		return {}
	from commera.localization.market_prices import MarketPrices

	tags = get_or_compute(
		"tag_facet",
		{"filters": filters, "prices": MarketPrices.current().cache_key},
		CACHE_DOMAINS,
		lambda: shape(get_counts(filters)),
		ttl=CACHE_SECONDS,
	)
	return {"tags": tags} if tags else {}
