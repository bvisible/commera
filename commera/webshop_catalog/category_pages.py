# //// Neoffice — added file (no upstream equivalent)
"""A page for a parent item group, and the category list with the products a visitor finds in each category.
Everything here is behind `commera_category_tree`: with it off, Commera answers as it did."""

import frappe
from frappe.query_builder import DocType
from frappe.utils.nestedset import get_root_of

from commera.storefront_cache import get_or_compute
from commera.webshop_catalog.keys import is_on

COLLECTION = "Commera Collection"
COLLECTION_PRODUCT = "Collection Product"
CACHE_DOMAINS = ("catalog", "prices", "stock", "discounts", "shop")
CACHE_SECONDS = 300
# The filters that choose a category: the category facet drops them, like any facet drops its own.
CATEGORY_FILTERS = ("category", "category_collections", "subcategory_collections")


def is_ready() -> bool:
	return is_on("category_tree")


def get_tree() -> list[dict]:
	return get_or_compute("category_tree", None, ("catalog", "shop"), build_tree, ttl=CACHE_SECONDS)


def build_tree() -> list[dict]:
	"""The item group tree, pruned to the branches that hold a collection (a collection with no group stands alone)."""
	from commera.product_collections import STORE_COLLECTIONS
	from commera.shop_data import translate_categories

	collections = frappe.get_all(
		COLLECTION,
		filters={"enabled": 1, "route_slug": ("is", "set")},
		fields=["name", "title", "route_slug", "modified"],
		order_by="creation asc",
	)
	if not collections:
		return []
	translated = translate_categories(
		[
			frappe._dict(name=row.name, label=row.title, meta_title=None, meta_description=None)
			for row in collections
		]
	)
	by_title = {}
	for row, fields in zip(collections, translated, strict=True):
		by_title.setdefault(row.title, (row, fields["label"]))

	tops = {get_root_of("Item Group"), STORE_COLLECTIONS}
	nodes = {}
	for group in frappe.get_all(
		"Item Group",
		fields=["name", "parent_item_group", "custom_displayname", "modified"],
		order_by="lft asc",
	):
		if group.name not in tops:
			nodes[group.name] = new_node(group.name, group.custom_displayname or group.name, group.modified)
			nodes[group.name]["parent_group"] = group.parent_item_group
	for title, (row, label) in by_title.items():
		node = nodes.get(title) or nodes.setdefault(title, new_node(title, label, row.modified))
		node.update(handle=row.route_slug, label=label, collection=row.name, modified=row.modified)

	roots = []
	for node in nodes.values():
		parent = nodes.get(node.pop("parent_group", None))
		(parent["children"] if parent else roots).append(node)
	roots = sorted(filter(None, (prune(node) for node in roots)), key=lambda node: node["label"].casefold())
	set_handles(roots, {row.route_slug for row, _label in by_title.values()})
	return roots


def new_node(group: str, label: str, modified) -> dict:
	return {
		"handle": None,
		"label": label,
		"group": group,
		"collection": None,
		"collections": [],
		"children": [],
		"modified": modified,
	}


def prune(node: dict) -> dict | None:
	"""The node with only the children that lead to a collection, or None when none does."""
	children = [child for child in (prune(child) for child in node["children"]) if child]
	node["children"] = sorted(children, key=lambda child: child["label"].casefold())
	node["collections"] = [
		*([node["collection"]] if node["collection"] else []),
		*(name for child in node["children"] for name in child["collections"]),
	]
	return node if node["collections"] else None


def set_handles(nodes: list[dict], taken: set[str]):
	"""The address of a group with no collection: its name made into a slug, kept apart from the others."""
	for node in sorted_nodes(nodes):
		if node["handle"]:
			continue
		handle = frappe.scrub(node["group"])
		while handle in taken:
			handle += "_group"
		node["handle"] = handle
		taken.add(handle)


def sorted_nodes(nodes: list[dict]):
	for node in nodes:
		yield node
		yield from sorted_nodes(node["children"])


def find_node(handle: str | None) -> dict | None:
	if not handle or not is_ready():
		return None
	return next((node for node in sorted_nodes(get_tree()) if node["handle"] == handle), None)


def get_group_page(handle: str, get_seo) -> dict | None:
	"""The collection shape of a parent group's page, when it has no collection of its own."""
	node = find_node(handle)
	if not node or node["collection"]:
		return None
	return {
		"handle": node["handle"],
		"title": node["label"],
		"description": "",
		"image": None,
		"seo": get_seo(None, node["label"], None, False),
		"updated_at": str(node["modified"]),
	}


def get_branch_collections(handle: str) -> list[str] | None:
	"""The collections a category page lists when the category holds a branch, else None (its own, as ever)."""
	node = find_node(handle)
	return node["collections"] if node and (node["children"] or not node["collection"]) else None


def get_visible_products(filters: dict) -> dict[str, set[str]]:
	"""{collection: the products a visitor finds in it} under every filter but the category's."""
	from commera.utils import get_product_base_query

	narrowed = {key: value for key, value in filters.items() if key not in CATEGORY_FILTERS}
	variant, row = DocType("Style Attribute Variant"), DocType(COLLECTION_PRODUCT)
	rows = (
		get_product_base_query(narrowed, join_sizes=False, join_item=False)
		.inner_join(row)
		.on((row.product == variant.configurator) & (row.parenttype == COLLECTION))
		.select(variant.name, row.parent)
	).run()
	visible = {}
	for product, collection in rows:
		visible.setdefault(collection, set()).add(product)
	return visible


def get_facets(filters: dict) -> dict:
	"""`{"categories": [...]}` for the shop list, `{}` when the part is off or the list is a text search.
	A node is `{value, label, count, children}`: a parent counts each product of its branch once."""
	if not is_ready() or filters.get("search"):
		return {}
	from commera.localization.market_prices import MarketPrices

	categories = get_or_compute(
		"category_facet",
		{"filters": filters, "prices": MarketPrices.current().cache_key},
		CACHE_DOMAINS,
		lambda: shape_nodes(get_tree(), get_visible_products(filters)),
		ttl=CACHE_SECONDS,
	)
	return {"categories": categories}


def shape_nodes(nodes: list[dict], visible: dict[str, set[str]]) -> list[dict]:
	shaped = []
	for node in nodes:
		products = set().union(*(visible.get(name, set()) for name in node["collections"]))
		if products:
			shaped.append(
				{
					"value": node["handle"],
					"label": node["label"],
					"count": len(products),
					"children": shape_nodes(node["children"], visible),
				}
			)
	return shaped


def find_path(tree: list[dict], handle: str) -> list[dict]:
	for node in tree:
		if node["value"] == handle:
			return [node]
		if rest := find_path(node["children"], handle):
			return [node, *rest]
	return []


def get_trail_and_children(tree: list[dict], handle: str | None) -> tuple[list[dict], list[dict]]:
	"""The categories above the one in hand, top first, and the ones directly below it."""
	path = find_path(tree, handle) if handle else []
	return (path[:-1], path[-1]["children"]) if path else ([], [])


def get_rows(tree: list[dict], depth: int = 0) -> list[dict]:
	"""The tree flat, each node with its depth, for a list that is drawn in indentation."""
	return [
		row for node in tree for row in ({**node, "depth": depth}, *get_rows(node["children"], depth + 1))
	]
