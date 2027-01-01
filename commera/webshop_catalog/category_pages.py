# //// Neoffice — added file (no upstream equivalent)
"""A page for a parent item group, and the category list with the products a visitor finds in each category."""

from urllib.parse import quote

import frappe
from frappe.model.delete_doc import check_if_doc_is_dynamically_linked, check_if_doc_is_linked
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count
from frappe.utils import cint
from frappe.utils.nestedset import get_root_of

from commera import old_addresses
from commera.storefront.cache import get_or_compute
from commera.webshop_catalog import carriers, category_texts
from commera.webshop_catalog.facet_cache import cached_facet

COLLECTION = "Commera Collection"
COLLECTION_PRODUCT = "Collection Product"
CACHE_DOMAINS = ("catalog", "prices", "stock", "discounts", "shop")
CACHE_SECONDS = 300
# The filters that choose a category: the category facet drops them, like any facet drops its own.
CATEGORY_FILTERS = ("category", "category_collections", "subcategory_collections")


def get_tree() -> list[dict]:
	return get_or_compute("category_tree", None, ("catalog", "shop"), build_tree, ttl=CACHE_SECONDS)


def get_holders() -> set[str]:
	"""The groups that only hold categories and are none: the root, and Commera's Store Collections."""
	from commera.catalog.variants import STORE_COLLECTIONS

	return {get_root_of("Item Group"), STORE_COLLECTIONS}


def get_hidden_groups() -> set[str]:
	return set(
		get_or_compute("hidden_groups", None, ("catalog", "shop"), find_hidden_groups, ttl=CACHE_SECONDS)
	)


def find_hidden_groups() -> list[str]:
	"""The categories the shop does not show (the switch « On the shop » of the Catégories screen): switched off, or under one
	that is and does more than carry others (carriers.py). Empty on a site without the switch."""
	if not frappe.get_meta("Item Group").has_field("show_in_website"):
		return []
	holders, carried_by = get_holders(), carriers.get_carried_by()
	hidden, closed = set(), set()
	for name, parent, shown in frappe.get_all(
		"Item Group",
		fields=["name", "parent_item_group", "show_in_website"],
		order_by="lft asc",
		as_list=True,
	):
		if name in holders or (parent not in closed and cint(shown)):
			continue
		hidden.add(name)
		if parent in closed or name not in carried_by:
			closed.add(name)
	return sorted(hidden)


def get_hidden_collections() -> set[str]:
	"""The collections that are a hidden category: named as one (the tree attaches them by name) and not listed by the
	merchant under « Collections », which keeps a selection of their own."""
	return set(
		get_or_compute(
			"hidden_collections", None, ("catalog", "shop"), find_hidden_collections, ttl=CACHE_SECONDS
		)
	)


def find_hidden_collections() -> list[str]:
	from commera.webshop_catalog.listing import COLLECTION_GROUP, GROUP_FIELD

	hidden = get_hidden_groups()
	if not hidden:
		return []
	fields = ["name"]
	if frappe.get_meta(COLLECTION).has_field(GROUP_FIELD):
		fields.append(GROUP_FIELD)
	rows = frappe.get_all(COLLECTION, filters={"title": ("in", list(hidden))}, fields=fields)
	return [row.name for row in rows if row.get(GROUP_FIELD) != COLLECTION_GROUP]


def node_order(node: dict) -> tuple[int, str]:
	"""The order of the shop, as the Catégories screen sorts it: the heaviest first, then by name."""
	return (-node["weight"], node["label"].casefold())


def build_tree() -> list[dict]:
	"""The item group tree, pruned to the branches that hold a collection (a collection with no group stands alone).
	A hidden category is not on it, nor what it hides: what a mere carrier holds goes under the category above it."""
	from commera.storefront.shop_data import translate_categories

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
	twins = {}
	for row, fields in zip(collections, translated, strict=True):
		first, _label = by_title.setdefault(row.title, (row, fields["label"]))
		# Two products saved at once each made the collection of their category: one address, so one page lists both.
		if row is not first and row.route_slug == first.route_slug:
			twins.setdefault(row.title, []).append(row.name)

	left_out, carried_by = get_holders() | get_hidden_groups(), carriers.get_carried_by()
	weighted = frappe.get_meta("Item Group").has_field("weightage")
	nodes = {}
	for group in frappe.get_all(
		"Item Group",
		fields=[
			"name",
			"parent_item_group",
			"custom_displayname",
			"modified",
			"image",
			*(["weightage"] if weighted else []),
		],
		order_by="lft asc",
	):
		if group.name not in left_out:
			nodes[group.name] = new_node(group.name, group.custom_displayname or group.name, group.modified)
			parent = group.parent_item_group
			nodes[group.name]["parent_group"] = carried_by.get(parent, parent)
			nodes[group.name]["weight"] = cint(group.get("weightage"))
			nodes[group.name]["image"] = category_texts.get_public_image(group.image)
	hidden_collections = get_hidden_collections()
	for title, (row, label) in by_title.items():
		if row.name in hidden_collections:
			continue
		node = nodes.get(title) or nodes.setdefault(title, new_node(title, label, row.modified))
		node.update(handle=row.route_slug, label=label, collection=row.name, modified=row.modified)
		node["twins"] = twins.get(title, [])

	roots = []
	for node in nodes.values():
		parent = nodes.get(node.pop("parent_group", None))
		(parent["children"] if parent else roots).append(node)
	roots = sorted(filter(None, (prune(node) for node in roots)), key=node_order)
	set_handles(roots, {row.route_slug for row, _label in by_title.values()})
	return roots


def new_node(group: str, label: str, modified) -> dict:
	return {
		"handle": None,
		"label": label,
		"group": group,
		"collection": None,
		"twins": [],
		"collections": [],
		"children": [],
		"modified": modified,
		"weight": 0,
		"image": None,
	}


def prune(node: dict) -> dict | None:
	"""The node with only the children that lead to a collection, or None when none does."""
	children = [child for child in (prune(child) for child in node["children"]) if child]
	node["children"] = sorted(children, key=node_order)
	node["collections"] = [
		*([node["collection"], *node["twins"]] if node["collection"] else []),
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
	if not handle:
		return None
	return next((node for node in sorted_nodes(get_tree()) if node["handle"] == handle), None)


def get_category_addresses() -> dict[str, str]:
	"""The page of each category a visitor finds, for neoffice_theme's Catégories screen: only the webshop writes a
	`route` on an Item Group, so a category made without it has no address of its own to offer."""
	return {
		node["group"]: f"/products?category={quote(node['handle'], safe='')}"
		for node in sorted_nodes(get_tree())
	}


def show_new_category(doc, method=None):
	"""A category made from Commera is on the shop, as one added on the Catégories screen is: the switch is off by
	default, and a product filed under it would have no category page to be found on."""
	request = getattr(frappe.local, "request", None)
	if request and "/commera.api.admin." in request.path and doc.meta.has_field("show_in_website"):
		doc.show_in_website = 1


def forget_the_sitemaps(*_args, **_kwargs):
	"""The old shop keeps its sitemaps for hours: a category switched, moved, renamed or deleted is read again now, and
	once the change is committed."""
	from commera.webshop_catalog.migration import clear_sitemaps

	clear_sitemaps()
	frappe.db.after_commit.add(clear_sitemaps)


def follow_deleted_group(doc, method=None):
	"""after_delete of an Item Group: the empty collection that was its page goes, and the old addresses that led there
	lead to the category above. One that still lists products, or that something else uses, keeps its page."""
	rows = frappe.get_all(COLLECTION, filters={"title": doc.name}, fields=["name", "title", "route_slug"])
	mirrors = get_groups_of_collections(rows)
	gone = set()
	for row in rows:
		if row.name not in mirrors or is_in_use(row.name):
			continue
		frappe.delete_doc(COLLECTION, row.name, ignore_permissions=True)
		gone.add(row.route_slug)
	for handle in filter(None, gone):
		if not frappe.db.exists(COLLECTION, {"route_slug": handle}):
			lead_old_addresses(handle, get_page_above(doc.parent_item_group))


def is_in_use(collection: str) -> bool:
	"""Asked before the delete: a refusal there would come after its translations are gone, and stop the group's."""
	if frappe.db.exists(COLLECTION_PRODUCT, {"parenttype": COLLECTION, "parent": collection}):
		return True
	doc = frappe.get_doc(COLLECTION, collection)
	try:
		check_if_doc_is_linked(doc)
		check_if_doc_is_dynamically_linked(doc)
	except frappe.LinkExistsError:
		frappe.clear_last_message()
		return True
	return False


def get_page_above(group: str | None) -> str:
	"""The page of the nearest category above that has one, else the whole list."""
	handles = {node["group"]: node["handle"] for node in sorted_nodes(build_tree())}
	while group:
		if handle := handles.get(group):
			return get_page_address(handle)
		group = frappe.db.get_value("Item Group", group, "parent_item_group")
	return "/products"


def get_page_address(handle: str) -> str:
	return f"/products?category={quote(handle)}"


def lead_old_addresses(handle: str, target: str):
	frappe.db.set_value(old_addresses.DOCTYPE, {"target": get_page_address(handle)}, "target", target)


def get_groups_of_collections(rows: list) -> dict[str, str]:
	"""{collection: the category it is}, for those named as one; a selection the merchant made by hand is none."""
	from commera.webshop_catalog.listing import COLLECTION_GROUP, GROUP_FIELD

	groups = {row.name: row.title for row in rows if row.title}
	if groups and frappe.get_meta(COLLECTION).has_field(GROUP_FIELD):
		for name in frappe.get_all(
			COLLECTION, filters={"name": ["in", list(groups)], GROUP_FIELD: COLLECTION_GROUP}, pluck="name"
		):
			del groups[name]
	return groups


def get_group_page(handle: str, get_seo) -> dict | None:
	"""The collection shape of a parent group's page, when it has no collection of its own."""
	node = find_node(handle)
	if not node or node["collection"]:
		return None
	page = {
		"handle": node["handle"],
		"title": node["label"],
		"description": "",
		"image": None,
		"seo": get_seo(None, node["label"], None, False),
		"updated_at": str(node["modified"]),
	}
	return category_texts.dress(page, category_texts.get_page_texts([node["group"]]).get(node["group"]))


def get_branch_collections(handle: str) -> list[str] | None:
	"""The collections a category page lists when there are several, else None (its own, as ever)."""
	return get_branch(find_node(handle))


def get_branch(node: dict | None) -> list[str] | None:
	several = node and (node["children"] or node["twins"] or not node["collection"])
	return node["collections"] if several else None


def get_visible_products(filters: dict) -> tuple[dict[str, set[str]], dict[str, int]]:
	"""`{collection: its products}`, and `{product: its pages a visitor finds}` under every filter but the category's.
	Read apart: joined, they are a row for each page in each of its collections, on every list."""
	from commera.catalog.grid import get_product_base_query

	narrowed = {key: value for key, value in filters.items() if key not in CATEGORY_FILTERS}
	variant = DocType("Style Attribute Variant")
	pages = dict(
		get_product_base_query(narrowed, join_sizes=False, join_item=False)
		.select(variant.configurator, Count(variant.name).distinct())
		.where(variant.configurator.notnull())
		.groupby(variant.configurator)
		.run()
	)
	return get_members(pages), pages


def get_members(shown) -> dict[str, set[str]]:
	"""`{collection: its products}`, among the products `shown`."""
	members = {}
	for collection, product in frappe.get_all(
		COLLECTION_PRODUCT, filters={"parenttype": COLLECTION}, fields=["parent", "product"], as_list=True
	):
		if product in shown:
			members.setdefault(collection, set()).add(product)
	return members


def get_facets(filters: dict) -> dict:
	"""`{"categories": [...]}` for the shop list, `{}` when the list is a text search.
	A node is `{value, label, count, children}`, and `image` when the category has one: a parent counts each product of its branch once."""
	if filters.get("search"):
		return {}
	categories = cached_facet(
		"category_facet",
		filters,
		CACHE_DOMAINS,
		lambda: shape_nodes(get_tree(), *get_visible_products(filters)),
		ttl=CACHE_SECONDS,
	)
	return {"categories": categories}


def shape_nodes(nodes: list[dict], members: dict[str, set[str]], pages: dict[str, int]) -> list[dict]:
	shaped = []
	for node in nodes:
		products = set().union(*(members.get(name, set()) for name in node["collections"]))
		if products:
			shaped.append(
				{
					"value": node["handle"],
					"label": node["label"],
					"count": sum(pages[product] for product in products),
					"children": shape_nodes(node["children"], members, pages),
					**({"image": node["image"]} if node["image"] else {}),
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
