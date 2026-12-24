# //// Neoffice — added file (no upstream equivalent)
"""A category this shop does not show has no page: its address leads to the category above that the shop shows, else to
the whole list. The redirect is temporary: the merchant may switch the category on again."""

from collections.abc import Iterator
from urllib.parse import parse_qsl, urlencode

import frappe
from frappe.query_builder import DocType
from werkzeug.wrappers import Response

from commera import shop
from commera.localization import get_route_path, url
from commera.storefront_cache import _is_tracking_param, get_or_compute
from commera.webshop_catalog.category_pages import (
	CACHE_SECONDS,
	COLLECTION,
	COLLECTION_PRODUCT,
	find_path,
	get_facets,
	get_groups_of_collections,
	get_hidden_collections,
	get_hidden_groups,
	get_tree,
	sorted_nodes,
)

LISTING = "products"
# What the visitor keeps of the closed address: his words, and where he came from.
KEPT = frozenset({"search"})


def get_closed_collections() -> set[str]:
	"""The collections that are a category this shop does not show: switched off, or with nothing it sells."""
	unsold = {name for node in get_unsold_nodes() for name in (node["collection"], *node["twins"]) if name}
	return get_hidden_collections() | unsold


def leave_out_closed(rows: list) -> list:
	"""The collections among `rows` that have a page here: the others are nothing to suggest."""
	closed = get_closed_collections()
	return [row for row in rows if row.name not in closed]


def get_unsold_nodes() -> list[dict]:
	"""The categories whose products are all sold by other shops. One with no product at all is only empty."""
	if not shop.get_listing_scope():
		return []
	return get_or_compute(
		"unsold_categories", None, ("catalog", "shop"), find_unsold_nodes, ttl=CACHE_SECONDS
	)


def find_unsold_nodes() -> list[dict]:
	page, row = DocType(shop.PAGE), DocType(COLLECTION_PRODUCT)
	online = (
		frappe.qb.from_(page)
		.join(row)
		.on((row.product == page.configurator) & (row.parenttype == COLLECTION))
		.select(row.parent)
		.distinct()
		.where(page.is_published == 1)
	)
	anywhere = {name for (name,) in online.run()}
	here = {name for (name,) in online.where(shop.page_condition(page)).run()}
	return [
		node
		for node in sorted_nodes(get_tree())
		if anywhere.intersection(node["collections"]) and not here.intersection(node["collections"])
	]


def get_way_out(category: str, subcategories: list[str]) -> str | None:
	"""Where the address of these handles leads, or None when it names no closed category."""
	if category and is_closed(category):
		return get_address_above(category)
	closed = [handle for handle in subcategories if is_closed(handle)]
	if not closed:
		return None
	if kept := [handle for handle in subcategories if handle not in closed]:
		scope = {"category": category} if category else {}
		return f"/{LISTING}?" + urlencode({**scope, "subcategory": ",".join(kept)})
	return get_address_above(closed[0])


def is_closed(handle: str) -> bool:
	if find_path(get_facets({}).get("categories", []), handle):
		return False
	if any(node["handle"] == handle for node in get_unsold_nodes()):
		return True
	rows = get_rows(handle)
	if any(row.enabled for row in rows):
		hidden = get_hidden_collections()
		return all(row.name in hidden for row in rows if row.enabled)
	return bool(rows) or get_group(handle) in get_hidden_groups()


def get_rows(handle: str) -> list[dict]:
	"""The collections at this address. Only a category follows its group: a selection stands alone."""
	return frappe.get_all(
		COLLECTION,
		filters={"route_slug": handle},
		fields=["name", "title", "enabled"],
		order_by="creation asc",
	)


def get_group(handle: str) -> str | None:
	"""The category at this address."""
	if group := next(iter(get_groups_of_collections(get_rows(handle)).values()), None):
		return group
	if node := next((node for node in sorted_nodes(get_tree()) if node["handle"] == handle), None):
		return node["group"]
	# A hidden category that holds only others is on no tree: its address was its name (set_handles).
	return next((name for name in get_hidden_groups() if handle in (name, frappe.scrub(name))), None)


def get_address_above(handle: str) -> str:
	"""The nearest category above that a visitor of this shop finds, else the whole list."""
	shown = get_facets({}).get("categories", [])
	handles = {node["group"]: node["handle"] for node in sorted_nodes(get_tree())}
	for group in get_groups_above(get_group(handle)):
		if (above := handles.get(group)) and find_path(shown, above):
			return f"/{LISTING}?" + urlencode({"category": above})
	return f"/{LISTING}"


def get_groups_above(group: str | None) -> Iterator[str]:
	while group and (group := frappe.db.get_value("Item Group", group, "parent_item_group")):
		yield group


class ClosedCategoryRedirect:
	def __init__(self, path, http_status_code=None):
		self.path = path
		self.target = None

	def can_render(self):
		# Every request of the website comes through here: the address is read before anything else.
		request = getattr(frappe.local, "request", None)
		if not request or request.method not in ("GET", "HEAD") or get_route_path().strip("/") != LISTING:
			return False
		category = request.args.get("category", "").strip()
		subcategories = [handle for handle in request.args.get("subcategory", "").split(",") if handle]
		if not category and not subcategories:
			return False
		if target := get_way_out(category, subcategories):
			self.target = url(add_kept(target, request.query_string.decode(errors="replace")))
		return bool(self.target)

	def render(self):
		return Response(status=302, headers={"Location": self.target, "Cache-Control": "no-store"})


def add_kept(target: str, query: str) -> str:
	kept = [(name, value) for name, value in parse_qsl(query) if name in KEPT or _is_tracking_param(name)]
	return target + ("&" if "?" in target else "?") + urlencode(kept) if kept else target
