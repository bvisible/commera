# //// Neoffice — added file (no upstream equivalent)
"""The webshop's picture point, category slideshow and categories page.
Each answers nothing when the site has no field for it or the merchant chose nothing."""

import re
from html import unescape
from urllib.parse import quote

import frappe
from frappe import _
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
	"""Every category, brand and collection that has something to show, as tiles."""
	groups = [
		{"key": CATEGORY_GROUP, "title": _("Categories"), "tiles": get_collection_tiles(CATEGORY_GROUP)},
		{"key": "Brand", "title": _("Brands"), "tiles": get_brand_tiles()},
		{"key": COLLECTION_GROUP, "title": _("Collections"), "tiles": get_collection_tiles(COLLECTION_GROUP)},
	]
	return {"slides": get_page_slides(), "groups": [group for group in groups if group["tiles"]]}


def get_page_slides() -> list[dict]:
	if not has_field("Commera Settings", CATEGORIES_SLIDESHOW_FIELD):
		return []
	return get_slides(frappe.db.get_single_value("Commera Settings", CATEGORIES_SLIDESHOW_FIELD))


def in_tree_order(handles: list[str]) -> list[str]:
	"""The categories as the category tree orders them: a category before what sits under it, the siblings by the
	shop's weight. A collection that is no category of the tree keeps its place, after them."""
	from commera.webshop_catalog import category_pages

	nodes = category_pages.sorted_nodes(category_pages.get_tree())
	positions = {node["handle"]: position for position, node in enumerate(nodes)}
	return sorted(handles, key=lambda handle: positions.get(handle, len(positions)))


def get_collection_tiles(group: str) -> list[dict]:
	"""One tile per enabled collection of the group, counted as its own page counts it: a card that leads to an
	empty page is never drawn."""
	from commera.sdk import catalog  # it imports this module

	if not has_field(COLLECTION, GROUP_FIELD):
		return []
	handles = frappe.get_all(
		COLLECTION,
		filters={**catalog.COLLECTION_FILTERS, GROUP_FIELD: group},
		pluck="route_slug",
		order_by="title asc",
	)
	if group == CATEGORY_GROUP:
		handles = in_tree_order(handles)
	tiles = []
	in_stock = opens_in_stock()
	for handle in handles:
		products = catalog.list_products(collection=handle, page_size=1, in_stock=in_stock)
		# A category switched off has no page, so it draws no card.
		if not products["total"] or not (collection := catalog.get_collection(handle)):
			continue
		first = products["products"][0] if products["products"] else {}
		tiles.append(
			{
				"title": collection["title"],
				"url": url(f"/products?category={quote(handle, safe='')}"),
				"image": collection["image"] or first.get("image"),
				# The point of a picture borrowed from a product goes with it.
				"position": None if collection["image"] else first.get("image_position"),
				"count": products["total"],
			}
		)
	return tiles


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
	from commera.sdk import catalog  # it imports this module

	facets = catalog.list_products(page_size=1, in_stock=opens_in_stock())["facets"]["brands"]
	names = [facet["value"] for facet in facets]
	logos = dict(
		frappe.get_all("Brand", filters={"name": ["in", names]}, fields=["name", "image"], as_list=True)
	)
	return [
		{
			"title": facet["value"],
			"url": url(f"/products?brands={quote(facet['value'])}"),
			"image": logos.get(facet["value"]),
			"count": facet["count"],
		}
		for facet in facets
	]
