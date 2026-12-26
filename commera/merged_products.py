# //// Neoffice — added file (no upstream equivalent): two items merged in the ERP are one product of the shop.
"""Merging two items leaves the shop with two pages that sell the same thing. The page that sells nothing more is merged
into the one kept, by Frappe's own rename: its reviews, its favourites, its menus and its old addresses follow. The
merge never puts an item on sale without a word, nor back on sale one the merchant took off."""

import frappe
from frappe import _
from frappe.model.rename_doc import rename_doc
from frappe.utils import escape_html

from commera import shop
from commera.old_addresses import DOCTYPE, LISTING, PAGE, PRODUCT_PREFIX, page_address, remember
from commera.webshop_catalog.website_items import has_website_items

CONFIGURATOR = "Style Attribute Configurator"
RECOMMENDED = "Recommended Variant"
IMAGE = "Website Slideshow Item"


def note_pages_before_merge(doc, method=None, old=None, new=None, merge=False):
	"""before_rename of an Item: once merged, nothing says any more which pages were those of the item that leaves."""
	if not merge:
		return
	merge_website_items_of(old, new)
	frappe.flags.commera_merged_pages = frappe.get_all(PAGE, {"item_style": old}, pluck="name")
	leaving, kept = (frappe.db.get_value(CONFIGURATOR, {"item_template": item}) for item in (old, new))
	if leaving and kept:
		# A product has one configurator, and the database refuses the second.
		merge_configurators(leaving, kept)


def merge_website_items_of(old: str, new: str):
	"""The webshop, when it is installed, has asked for it already (`merge_website_items`): without it, nobody does."""
	if not has_website_items():
		return
	leaving, kept = (frappe.db.get_value("Website Item", {"item_code": item}) for item in (old, new))
	if leaving and kept:
		merge_website_items(leaving, kept)


def merge_website_items(leaving: str, kept: str):
	"""Called by the webshop in the place of its refusal: what links to the Website Item that leaves follows."""
	frappe.flags.commera_merging_website_items = True
	try:
		merge_records("Website Item", leaving, kept)
	finally:
		frappe.flags.commera_merging_website_items = False


def follow_merged_item(doc, method=None, old=None, new=None, merge=False):
	"""after_rename of an Item merged into another: a page of the item that leaves which sells nothing more than one of
	the item kept is merged into it, and an item that was off sale stays so. A page that sells something else, or in
	another shop, stays: the item kept takes it when it has none."""
	merged = frappe.flags.pop("commera_merged_pages", None) if merge else None
	if not merged:
		return
	own = frappe.get_all(
		PAGE,
		{"item_style": new, "name": ["not in", merged]},
		["name", "route", "display_name", "is_published"],
		order_by="creation asc, name asc",
	)
	online = [page for page in own if page.is_published and page.route]
	offline = [page for page in own if not page.is_published]
	title = escape_html(doc.item_name or new)
	told = []
	for name in merged:
		page = frappe.db.get_value(
			PAGE, name, ["name", "route", "display_name", "is_published"], as_dict=True
		)
		if same := next((other for other in online if is_covered(name, other.name)), None):
			merge_pages(page, same)
			said = _("The page “{0}” has left the shop: its address now leads to “{1}”.").format(
				escape_html(page.display_name), escape_html(same.display_name)
			)
		elif same := next((other for other in offline if sells_the_same(name, other.name)), None):
			said = leave_the_shop(page, same, title)
		else:
			# The item kept had nothing on sale until now, and nobody asked for it to be.
			said = None if online else say_it_is_on_sale(page, title)
		if page.is_published and said:
			told.append(said)
	if not online:
		tick_as_its_pages(new)
	if told:
		# An alert: the form leaves for the item kept, and closes any window on its way.
		frappe.msgprint("<br>".join(told), alert=True, indicator="blue")


def leave_the_shop(page, kept, title: str) -> str:
	"""The item kept is off sale: the page of the other goes, and whoever asks for it finds the category."""
	from commera.webshop_catalog.category_pages import get_page_above

	target = get_page_above(frappe.db.get_value(PAGE, kept.name, "item_group"))
	merge_pages(page, kept, target)
	name = escape_html(page.display_name)
	if target == f"/{LISTING}":
		return _(
			"“{0}” stays off sale: the page “{1}” has left the shop, and its address now leads to the list of products."
		).format(title, name)
	return _(
		"“{0}” stays off sale: the page “{1}” has left the shop, and its address now leads to its category."
	).format(title, name)


def say_it_is_on_sale(page, title: str) -> str:
	link = f'<a href="{escape_html(page_address(page.route or ""))}" target="_blank">{escape_html(page.display_name)}</a>'
	return _("“{0}” is now on sale in the shop, on the page of the item merged into it: {1}.").format(
		title, link
	)


def tick_as_its_pages(item: str):
	"""The Website Item kept says whether its item was sold before the merge; its variants keep what each says."""
	if has_website_items():
		is_online = bool(frappe.db.exists(PAGE, {"item_style": item, "is_published": 1}))
		frappe.db.set_value("Website Item", {"item_code": item}, "published", int(is_online))
		if is_online and frappe.get_meta("Item").has_field("published_in_website"):
			# The form of the item reads it: without it, it still offers « Publish in Website ».
			frappe.db.set_value("Item", item, "published_in_website", 1)


def is_covered(page: str, other: str) -> bool:
	"""Whether `other` sells all that `page` sells, in every shop that sells it."""
	return sells_the_same(page, other) and get_shops(page) <= get_shops(other)


def sells_the_same(page: str, other: str) -> bool:
	return get_items_sold(page) <= get_items_sold(other)


def get_items_sold(page: str) -> set[str]:
	return set(frappe.get_all("Color Size Item", {"parent": page, "parenttype": PAGE}, pluck="item_code"))


def get_shops(page: str) -> set[str]:
	"""The shops that sell a page: those it names, else every shop that sells the whole catalogue."""
	from commera import shop_catalogue

	named = set(frappe.get_all(shop.LISTING, {"parent": page, "parenttype": PAGE}, pluck="shop"))
	return named or {row.name for row in shop_catalogue.get_shops() if not row.only_listed}


def merge_configurators(leaving: str, kept: str):
	"""The pages, the menus, the collections and the picks of the product that leaves go under the one kept."""
	drop_doubles("Collection Product", "product", leaving, kept)
	take_picks(leaving, kept)
	merge_records(CONFIGURATOR, leaving, kept)
	drop_own_picks(kept)


def merge_pages(page, kept, target: str | None = None):
	"""`page` goes into `kept`; its addresses lead to `target`, else to the page kept."""
	target = target or page_address(kept.route)
	drop_doubles(RECOMMENDED, "item_variant", page.name, kept.name)
	drop_doubles("Commera Wishlist Item", "product", page.name, kept.name, owned_by="user")
	if not frappe.db.exists(IMAGE, {"parent": kept.name, "parenttype": PAGE}):
		frappe.db.set_value(IMAGE, {"parent": page.name, "parenttype": PAGE}, "parent", kept.name)
	if page.route:
		# Before the page goes: once deleted, its addresses would follow the first page of the product.
		frappe.db.set_value(DOCTYPE, {"target": page_address(page.route)}, "target", target)
	merge_records(PAGE, page.name, kept.name)
	if page.route:
		remember(PRODUCT_PREFIX + page.route, target)
	recount_reviews(kept.name)


def merge_records(doctype: str, leaving: str, kept: str):
	"""Every link to `leaving` leads to `kept`, and `leaving` is deleted. The right was asked for the item itself."""
	rename_doc(
		doctype, leaving, kept, merge=True, ignore_permissions=True, show_alert=False, rebuild_search=False
	)
	if doctype == CONFIGURATOR:
		from commera.commera_ecommerce.doctype.commera_menu.menu_links import clear_menu_tree_cache

		# A link moved by the rename saves no menu.
		clear_menu_tree_cache()


def drop_doubles(doctype: str, fieldname: str, leaving: str, kept: str, owned_by: str = "parent"):
	"""A list that holds both records would hold the one kept twice: the row of the one that leaves goes."""
	if holders := frappe.get_all(doctype, {fieldname: kept}, pluck=owned_by):
		frappe.db.delete(doctype, {fieldname: leaving, owned_by: ["in", holders]})


def take_picks(leaving: str, kept: str):
	"""The products the merchant advises beside the one that leaves are advised beside the one kept, after its own."""
	filters = {"parenttype": CONFIGURATOR, "parentfield": "recommended_items"}
	own = frappe.get_all(RECOMMENDED, {**filters, "parent": kept}, pluck="item_variant")
	rows = frappe.get_all(
		RECOMMENDED, {**filters, "parent": leaving}, ["name", "item_variant"], order_by="idx asc"
	)
	for idx, row in enumerate((row for row in rows if row.item_variant not in own), start=len(own) + 1):
		frappe.db.set_value(RECOMMENDED, row.name, {"parent": kept, "idx": idx})


def drop_own_picks(configurator: str):
	"""A product is not advised beside itself: the one that leaves may have been, beside the one kept."""
	if pages := frappe.get_all(PAGE, {"configurator": configurator}, pluck="name"):
		frappe.db.delete(
			RECOMMENDED,
			{"parent": configurator, "parenttype": CONFIGURATOR, "item_variant": ["in", pages]},
		)


def recount_reviews(page: str):
	from commera.commera_ecommerce.doctype.product_review.product_review import recompute_variant_rating

	recompute_variant_rating(page)
