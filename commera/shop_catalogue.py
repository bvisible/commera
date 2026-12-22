# //// Neoffice — added file (no upstream equivalent)
"""Which products each shop sells, for the merchant's screens: shop.py answers the same for one shopper's request.
A page names its shops (`custom_shops`); one that names none is sold in every shop that sells the whole catalogue."""

import frappe
from frappe import _
from frappe.utils import cint

from commera import shop
from commera.storefront_cache import bump_catalog
from commera.webshop_catalog import shop_listing


def get_shops() -> list:
	"""Every shop, the main one first: name, title, primary_domain, price_list, is_default, only_listed, online."""
	if not shop.has_profiles():
		return []
	fields = ["name", "title", "primary_domain", "price_list", "is_default", "enabled", "website_online"]
	if frappe.get_meta("Website Profile").has_field(shop.ONLY_LISTED_FIELD):
		fields.append(f"{shop.ONLY_LISTED_FIELD} as only_listed")
	rows = frappe.get_all("Website Profile", fields=fields, order_by="is_default desc, title asc")
	for row in rows:
		row.title, row.only_listed = row.title or row.name, cint(row.only_listed)
		row.online = bool(cint(row.enabled) and cint(row.website_online))
	return rows


def get_short_titles(shops: list) -> dict:
	"""The titles without the words they all start with, for a narrow column."""
	words = [row.title.split() for row in shops]
	common = 0
	while len(words) > 1 and all(len(title) > common + 1 for title in words):
		if len({title[common].casefold() for title in words}) > 1:
			break
		common += 1
	return {row.name: " ".join(title[common:]) for row, title in zip(shops, words, strict=True)}


def get_sold_in(products: list, shops: list | None = None) -> dict:
	"""product -> the set of the shops that sell at least one of its pages. A product with no page is sold nowhere."""
	shops = get_shops() if shops is None else shops
	sold = {product: set() for product in products}
	if not products or not shops:
		return sold
	pages = frappe.get_all(
		shop.PAGE, filters={"item_style": ["in", list(sold)]}, fields=["name", "item_style"]
	)
	listed = {}
	for row in frappe.get_all(
		shop.LISTING,
		filters={"parenttype": shop.PAGE, "parent": ["in", [page.name for page in pages] or [""]]},
		fields=["parent", "shop"],
	):
		listed.setdefault(row.parent, set()).add(row.shop)
	known = {row.name for row in shops}
	whole = {row.name for row in shops if not row.only_listed}
	for page in pages:
		named = listed.get(page.name)
		sold[page.item_style] |= named & known if named else whole
	return sold


def get_sold_criterion(product, name: str):
	"""The condition on the product column `product`: the shop `name` sells one of its pages."""
	from pypika.terms import ExistsCriterion, ValueWrapper

	only_listed = next((row.only_listed for row in get_shops() if row.name == name), None)
	if only_listed is None:
		frappe.throw(_("This shop does not exist."), frappe.DoesNotExistError)
	page, listing = frappe.qb.DocType(shop.PAGE), frappe.qb.DocType(shop.LISTING)
	named = (
		frappe.qb.from_(listing)
		.select(ValueWrapper(1))
		.where((listing.parent == page.name) & (listing.parenttype == shop.PAGE))
	)
	sells = ExistsCriterion(named.where(listing.shop == name))
	if not only_listed:
		sells = sells | ExistsCriterion(named).negate()
	return ExistsCriterion(
		frappe.qb.from_(page).select(ValueWrapper(1)).where((page.item_style == product) & sells)
	)


def to_rows(wanted: set, shops: list, product: str) -> list:
	"""The rows that say `wanted`. No row means every shop of the whole catalogue: a product cannot say « nowhere »
	while there is one, so the last shop is not taken from it."""
	if not wanted:
		title = frappe.db.get_value("Item", product, "item_name") or product
		frappe.throw(_("{0} stays in one shop at least: unpublish it to sell it nowhere.").format(title))
	whole = {row.name for row in shops if not row.only_listed}
	return [] if wanted == whole else sorted(wanted)


def write_shops(wanted: dict) -> list:
	"""Write the shops of each product (product -> set); returns the products that changed. All or none."""
	shops = get_shops()
	before = get_sold_in(list(wanted), shops)
	rows = {
		product: to_rows(names, shops, product)
		for product, names in wanted.items()
		if names != before[product]
	}
	pages_of = {}
	filters = {"item_style": ["in", list(rows) or [""]]}
	for page in frappe.get_all(shop.PAGE, filters=filters, fields=["name", "item_style"]):
		pages_of.setdefault(page.item_style, []).append(page.name)
	for product, names in rows.items():
		if not (pages := pages_of.get(product)):
			title = frappe.db.get_value("Item", product, "item_name") or product
			frappe.throw(_("{0} has no page in the shop yet: add its options first.").format(title))
		write_website_items(product, names)
		for page in pages:
			shop_listing.set_page_shops(page, names)
	if rows:
		bump_catalog()
	return list(rows)


def write_website_items(product: str, names: list) -> None:
	"""While the old shop's items are there, the pages are rewritten from them: they must say the same."""
	if not shop_listing.has_source():
		return
	codes = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name")]
	for parent in frappe.get_all("Website Item", filters={"item_code": ["in", codes]}, pluck="name"):
		filters = {"parenttype": "Website Item", "parent": parent}
		frappe.db.delete(shop_listing.SITES, filters)
		for index, name in enumerate(names, 1):
			row = {"doctype": shop_listing.SITES, "parentfield": "neo_website_profiles", "idx": index}
			frappe.get_doc(row | filters | {"website_profile": name}).db_insert()
		frappe.clear_document_cache("Website Item", parent)


# A shop that takes the whole catalogue or leaves it, a colour added to a product.


def get_named_products() -> list:
	"""The products that name their shops: the others are in every shop of the whole catalogue."""
	pages = frappe.get_all(shop.LISTING, filters={"parenttype": shop.PAGE}, pluck="parent", distinct=True)
	filters = {"name": ["in", pages or [""]], "item_style": ["is", "set"]}
	return frappe.get_all(shop.PAGE, filters=filters, pluck="item_style", distinct=True)


def take_whole_catalogue(name: str) -> None:
	"""The shop `name` now sells the whole catalogue: a product that names all the other such shops, because it is in a
	chosen one too, names this one as well. A product kept to some shops, be they all the others, stays theirs."""
	shops = get_shops()
	others = {row.name for row in shops if not row.only_listed and row.name != name}
	sold = get_sold_in(get_named_products(), shops)
	write_shops(
		{product: names | {name} for product, names in sold.items() if others and others < names - {name}}
	)


def refuse_an_empty_catalogue(name: str) -> None:
	"""The last shop of the whole catalogue cannot leave it while products name no shop, drafts too: they would be sold
	nowhere. A shop that is offline sells nothing: it does not stand in for one that is online."""
	shops = get_shops()
	online = any(row.online for row in shops if row.name == name)
	if any(row.online or not online for row in shops if row.name != name and not row.only_listed):
		return
	filters = [["item_style", "is", "set"], ["item_style", "not in", get_named_products() or [""]]]
	products = frappe.get_all(shop.PAGE, filters=filters, pluck="item_style", distinct=True)
	if products:
		frappe.throw(
			_(
				"No other shop sells the whole catalogue: {0} products would be sold nowhere. Give another shop the whole catalogue first."
			).format(len(products))
		)


def follow_the_product(doc, method=None) -> None:
	"""before_insert of a product page: a new colour is sold where the other pages of its product are."""
	if not doc.item_style or not doc.meta.has_field("custom_shops") or doc.get("custom_shops"):
		return
	doc.set("custom_shops", [{"shop": name} for name in shop_listing.get_page_shops(doc.item_style)])
