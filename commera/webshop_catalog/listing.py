# //// Neoffice — added file (no upstream equivalent)
"""The webshop's picture point, category slideshow and categories page.
Each answers nothing when the site has no field for it or the merchant chose nothing."""

import re
from html import unescape
from urllib.parse import quote

import frappe
from frappe import _
from frappe.query_builder import DocType, Order
from frappe.utils import cint, create_batch, cstr, strip_html

from commera.sdk.format import image_url, url
from commera.webshop_catalog import category_texts

PAGE = "Style Attribute Variant"
COLLECTION = "Commera Collection"
FOCUS_FIELD = "custom_image_focus"
SLIDESHOW_FIELD = "custom_slideshow"
GROUP_FIELD = "custom_listing_group"
CATEGORIES_SLIDESHOW_FIELD = "custom_categories_slideshow"
CATEGORIES_PATH = "categories"
OCCASIONS_PATH = "occasions"
BRAND_LOGO_WIDTH = 480
# Not under pages/: the theme serves every file there; this page answers through `get_page_template`.
CATEGORIES_TEMPLATE = "keyed_pages/categories.html"
# The second-hand page is the shop list narrowed to the second-hand products: it has no page of its own.
OCCASIONS_TEMPLATE = "pages/products/list.html"
CATEGORY_GROUP = "Category"
COLLECTION_GROUP = "Collection"
# The webshop's choices, as the CSS object-position each one means.
FOCUS_POSITIONS = {
	"Center": "center center",
	"Top": "center top",
	"Bottom": "center bottom",
	"Left": "left center",
	"Right": "right center",
	"Top Left": "left top",
	"Top Right": "right top",
	"Bottom Left": "left bottom",
	"Bottom Right": "right bottom",
}
IN_CLAUSE_CHUNK_SIZE = 1000


def has_field(doctype: str, fieldname: str) -> bool:
	return bool(frappe.get_meta(doctype).has_field(fieldname))


def get_image_positions(page_names: list) -> dict[str, str]:
	"""{page: CSS object-position} for the pages whose merchant chose a point."""
	if not page_names or not has_field(PAGE, FOCUS_FIELD):
		return {}
	positions = {}
	for chunk in create_batch(list(page_names), IN_CLAUSE_CHUNK_SIZE):
		for name, focus in frappe.get_all(
			PAGE, filters={"name": ["in", chunk]}, fields=["name", FOCUS_FIELD], as_list=True
		):
			if focus in FOCUS_POSITIONS:
				positions[name] = FOCUS_POSITIONS[focus]
	return positions


def get_collection_slides(collection: str) -> dict:
	"""{"slides": [...]} of a collection that has a slideshow, else an empty dict: the answer stays what it was."""
	if not has_field(COLLECTION, SLIDESHOW_FIELD):
		return {}
	slides = get_slides(frappe.db.get_value(COLLECTION, collection, SLIDESHOW_FIELD))
	return {"slides": slides} if slides else {}


def get_slides(slideshow: str | None) -> list[dict]:
	if not slideshow:
		return []
	rows = frappe.get_all(
		"Website Slideshow Item",
		filters={"parent": slideshow, "parenttype": "Website Slideshow"},
		fields=["image", "heading", "description", "url"],
		order_by="idx",
	)
	return [
		{
			"image": row.image,
			"heading": as_text(row.heading),
			"description": as_text(row.description),
			"url": as_link(row.url),
		}
		for row in rows
		if row.image
	]


def as_text(value) -> str:
	"""The words of a slide: the old editor's tags and entities are dropped, the theme escapes what is left."""
	return unescape(strip_html(cstr(value))).strip()


def as_link(value) -> str | None:
	"""A page of this site or a web address; anything else (a script, a protocol-relative address) is dropped."""
	value = cstr(value).strip()
	# A browser drops tab, CR and LF from an address: "/<tab>/host" leaves the site.
	if re.search(r"[\x00-\x1f\x7f]", value):
		return None
	if value.startswith("/") and value[1:2] not in ("/", "\\"):
		return value
	return value if value.lower().startswith(("https://", "http://")) else None


def get_page_template(request_path: str) -> str | None:
	"""The theme page of ours that answers this address, when no route of the theme claims it."""
	if request_path == CATEGORIES_PATH:
		return CATEGORIES_TEMPLATE
	if request_path == OCCASIONS_PATH:
		return OCCASIONS_TEMPLATE
	return None


def opens_in_stock() -> bool:
	"""Whether the shop's lists open on what is in stock (Commera Settings)."""
	return bool(
		cint(frappe.db.get_single_value("Commera Settings", "custom_in_stock_by_default", cache=True))
	)


def get_categories_page() -> dict:
	"""Every category, brand and collection that has something to show, as tiles. Kept until the catalogue, the stock or a
	setting changes: the page itself is kept a minute only, and no visitor should pay the count again at each of them."""
	from commera.storefront.cache import get_or_compute  # it reads modules that import this one
	from commera.webshop_catalog.category_pages import CACHE_SECONDS

	groups = get_or_compute(
		"categories_page",
		None,
		("catalog", "stock", "shop"),
		read_groups,
		ttl=CACHE_SECONDS,
		should_cache=bool,
	)
	return {"slides": get_page_slides(), "groups": groups}


def read_groups() -> list[dict]:
	tiles = get_collection_tiles()
	groups = [
		{"key": CATEGORY_GROUP, "title": _("Categories"), "tiles": tiles[CATEGORY_GROUP]},
		{"key": "Brand", "title": _("Brands"), "tiles": get_brand_tiles()},
		{"key": COLLECTION_GROUP, "title": _("Collections"), "tiles": tiles[COLLECTION_GROUP]},
	]
	return [group for group in groups if group["tiles"]]


def get_page_slides() -> list[dict]:
	if not has_field("Commera Settings", CATEGORIES_SLIDESHOW_FIELD):
		return []
	return get_slides(frappe.db.get_single_value("Commera Settings", CATEGORIES_SLIDESHOW_FIELD))


def get_collection_tiles() -> dict[str, list[dict]]:
	"""{group: one tile per collection the merchant lists in it}, counted as its own page counts it: a card that leads to an
	empty page is never drawn. The products are read once for all of them: a list for each took a minute with 230."""
	from commera.sdk import catalog  # it imports this module
	from commera.search.record_builder import images_for_variants
	from commera.webshop_catalog import category_pages

	tiles = {CATEGORY_GROUP: [], COLLECTION_GROUP: []}
	if not has_field(COLLECTION, GROUP_FIELD):
		return tiles
	rows = frappe.get_all(
		COLLECTION,
		filters={**catalog.COLLECTION_FILTERS, GROUP_FIELD: ["in", list(tiles)]},
		fields=["name", "route_slug", GROUP_FIELD],
		order_by="title asc",
	)
	nodes = {}
	for node in category_pages.sorted_nodes(category_pages.get_tree()):
		nodes.setdefault(node["handle"], node)
	# The categories as the tree orders them: one before what sits under it, the siblings by the shop's weight. What is no
	# category of the tree keeps its place, after them.
	order = {handle: place for place, handle in enumerate(nodes)}
	rows.sort(
		key=lambda row: order.get(row.route_slug, len(order)) if row[GROUP_FIELD] == CATEGORY_GROUP else 0
	)

	names, places = read_pages_in_order()
	members = category_pages.get_members(places)
	# A category switched off has no page, so it is not among them and draws no card.
	shapes = {shape["handle"]: shape for shape in catalog.list_collections(menu_only=False)}
	drawn, borrowed = [], {}
	for row in rows:
		handle = row.route_slug
		listed = category_pages.get_branch(nodes.get(handle)) or [row.name]
		products = set().union(*(members.get(collection, ()) for collection in listed))
		if not products or handle not in shapes:
			continue
		drawn.append((row[GROUP_FIELD], shapes[handle], sum(len(places[product]) for product in products)))
		if not shapes[handle]["image"]:
			borrowed[handle] = names[min(places[product][0] for product in products)]
	images = images_for_variants(list(dict.fromkeys(borrowed.values()))) if borrowed else {}
	# The point of a picture borrowed from a product goes with it.
	positions = get_image_positions(list(dict.fromkeys(borrowed.values())))
	for group, shape, count in drawn:
		first = borrowed.get(shape["handle"])
		tiles[group].append(
			{
				"title": shape["title"],
				"url": url(f"/products?category={quote(shape['handle'], safe='')}"),
				"image": shape["image"] or images.get(first, {}).get("image"),
				"position": positions.get(first),
				"count": count,
			}
		)
	return tiles


def read_pages_in_order() -> tuple[list[str], dict[str, list[int]]]:
	"""The pages a visitor finds, in the order a list opens in, and `{product: the places of its pages there}`."""
	from commera.catalog.grid import get_product_base_query
	from commera.webshop_catalog import ranking

	page = DocType(PAGE)
	query = get_product_base_query(get_opening_filters(), join_sizes=False, join_item=False)
	if ranked := ranking.get_order_column(page):
		query = query.orderby(ranked, order=Order.desc)
	rows = query.select(page.name, page.configurator).orderby(page.name, order=Order.asc).run()
	places = {}
	for place, (_name, product) in enumerate(rows):
		places.setdefault(product, []).append(place)
	return [name for name, _product in rows], places


def get_opening_filters() -> dict:
	"""What narrows a list nobody has narrowed yet."""
	return {"in_stock": True} if opens_in_stock() else {}


def get_brand_page(name: str) -> dict | None:
	"""What the listing of one brand says of that brand: the old shop's brand page showed its name, logo and
	text, and read its Search engines fields."""
	# The Search engines fields come with a migrate (fields.py, « brand_page »): a site between two has none yet.
	fields = ["name", "brand", "image", "description"]
	fields += [field for field in ("seo_title", "seo_description") if frappe.db.has_column("Brand", field)]
	row = frappe.db.get_value("Brand", name, fields, as_dict=True)
	if not row:
		return None
	# A visitor cannot fetch a private file: its picture would be broken.
	logo = "" if "/private/" in (row.image or "") else row.image
	description = category_texts.one_line(category_texts.to_text(row.description))
	return {
		"title": row.brand or row.name,
		"logo": image_url(logo, BRAND_LOGO_WIDTH) if logo else "",
		"description": description,
		"seo_title": cstr(row.get("seo_title")).strip(),
		"seo_description": cstr(row.get("seo_description")).strip() or description,
	}


def get_brand_sitemap_rows() -> list[dict]:
	"""The brand pages a sitemap lists: every brand with something published, as the old shop's brand
	sitemap did."""
	from commera.search.facets import get_filter_brands  # it reads the listing, which imports this module

	names = get_filter_brands()
	if not names:
		return []
	return frappe.get_all(
		"Brand",
		filters={"name": ["in", names]},
		fields=["name", "modified"],
		order_by="name asc",
		limit_page_length=0,
	)


def get_brand_tiles() -> list[dict]:
	"""The brands the whole catalogue offers as a filter, with their logos and counts."""
	from commera.search.facets import get_facet_counts_qb  # it reads the listing, which imports this module

	counts = get_facet_counts_qb(get_opening_filters(), "brands")
	logos = dict(
		frappe.get_all(
			"Brand", filters={"name": ["in", list(counts)]}, fields=["name", "image"], as_list=True
		)
	)
	return [
		{
			"title": brand,
			"url": url(f"/products?brands={quote(brand)}"),
			"image": logos.get(brand),
			"count": count,
		}
		for brand, count in counts.items()
	]
