# //// Neoffice — added file (no upstream equivalent)
"""Which shops sell a product page, copied from the webshop's `Website Item.neo_website_profiles` (no row: every
shop). The page keeps it, so a site that leaves the webshop keeps its shops."""

import frappe
from frappe.utils import create_batch

from commera import shop
from commera.storefront_cache import bump_catalog

SITES = "Website Item Site"
CHUNK = 1000


def has_source() -> bool:
	"""Whether the webshop's Website Item lists its shops on this site, and the page can keep them."""
	return bool(
		frappe.db.exists("DocType", "Website Item", cache=True)
		and frappe.db.exists("DocType", SITES, cache=True)
		and frappe.db.exists("DocType", shop.LISTING, cache=True)
		and frappe.get_meta(shop.PAGE).has_field("custom_shops")
	)


def get_items(product: str) -> list:
	codes = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name")]
	return frappe.get_all("Website Item", filters={"item_code": ["in", codes]}, fields=["name", "item_code"])


def get_listed_shops(product: str, items: list | None = None) -> list:
	"""The shops the product's Website Items reserve it for: its own say, else every variant's together; [] when
	one of them says nothing, as the webshop read it (no row: every shop)."""
	items = get_items(product) if items is None else items
	rows = {}
	for row in frappe.get_all(
		SITES,
		filters={"parenttype": "Website Item", "parent": ["in", [item.name for item in items] or [""]]},
		fields=["parent", "website_profile"],
	):
		rows.setdefault(row.parent, set()).add(row.website_profile)
	if own := set().union(*[rows.get(item.name, set()) for item in items if item.item_code == product]):
		return sorted(own)
	variants = [rows.get(item.name) for item in items if item.item_code != product]
	if variants and all(variants):
		return sorted(set().union(*variants))
	return []


def sync_products(products) -> int:
	"""Write on each product's pages the shops its Website Items name; returns how many pages changed."""
	if not has_source():
		return 0
	changed = 0
	for product in dict.fromkeys(code for code in products if code):
		# A product the old shop does not know keeps what its pages say: it was never the old shop's to tell.
		if not (items := get_items(product)):
			continue
		shops = get_listed_shops(product, items)
		for page in frappe.get_all(shop.PAGE, filters={"item_style": product}, pluck="name"):
			changed += set_page_shops(page, shops)
	if changed:
		bump_catalog()
	return changed


def get_page_shops(product: str) -> list:
	"""The shops the pages of the product name, together; [] when one of them names none (no row: every shop)."""
	pages = frappe.get_all(shop.PAGE, filters={"item_style": product}, pluck="name")
	named = {}
	filters = {"parenttype": shop.PAGE, "parent": ["in", pages or [""]]}
	for row in frappe.get_all(shop.LISTING, filters=filters, fields=["parent", "shop"]):
		named.setdefault(row.parent, set()).add(row.shop)
	return sorted(set().union(*named.values())) if pages and len(named) == len(pages) else []


def follow_the_pages(doc, method=None) -> None:
	"""before_insert of a Website Item. Born without a shop, it would open to all of them a product its pages keep to
	some: the pages are written again from it."""
	if not doc.item_code or doc.get("neo_website_profiles") or not has_source():
		return
	product = frappe.db.get_value("Item", doc.item_code, "variant_of") or doc.item_code
	doc.set("neo_website_profiles", [{"website_profile": name} for name in get_page_shops(product)])


def set_page_shops(page: str, shops: list) -> int:
	filters = {"parent": page, "parenttype": shop.PAGE}
	if sorted(frappe.get_all(shop.LISTING, filters=filters, pluck="shop")) == shops:
		return 0
	frappe.db.delete(shop.LISTING, filters)
	for index, name in enumerate(shops, 1):
		frappe.get_doc(
			{
				"doctype": shop.LISTING,
				"parent": page,
				"parenttype": shop.PAGE,
				"parentfield": "custom_shops",
				"idx": index,
				"shop": name,
			}
		).db_insert()
	return 1


def backfill() -> int:
	"""after_migrate: every page takes the shops of its Website Items. Only the products that name a shop, and the
	pages that name one already, are read."""
	if not has_source():
		return 0
	named = frappe.get_all(SITES, filters={"parenttype": "Website Item"}, pluck="parent", distinct=True)
	codes = []
	for chunk in create_batch(named, CHUNK):
		codes += frappe.get_all("Website Item", filters={"name": ["in", chunk]}, pluck="item_code")
	pages = frappe.get_all(shop.LISTING, filters={"parenttype": shop.PAGE}, pluck="parent", distinct=True)
	if pages:
		codes += frappe.get_all(shop.PAGE, filters={"name": ["in", pages]}, pluck="item_style")
	products = set()
	for chunk in create_batch(list(set(filter(None, codes))), CHUNK):
		for item in frappe.get_all("Item", filters={"name": ["in", chunk]}, fields=["name", "variant_of"]):
			products.add(item.variant_of or item.name)
	return sync_products(sorted(products))
