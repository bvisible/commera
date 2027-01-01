# //// Neoffice — added file (no upstream equivalent): the item group of a product page follows its item.
"""Upstream fills the group of a page once, when it is empty. It never is where Stock Settings name a default item group,
and an item filed elsewhere later kept its page behind: the shop, the search, the products like it, the size chart,
Google and the partners' list read the wrong one."""

from collections import defaultdict

import frappe
from frappe.utils import create_batch
from frappe.utils.nestedset import get_root_of

from commera.catalog import collection_products as collections
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.search.build import enqueue_full_rebuild
from commera.search.source_sync import queue_variants
from commera.storefront.cache import bump_catalog
from commera.webshop_catalog.category_groups import COLLECTION, get_group_map, get_page_group

PAGE = "Style Attribute Variant"


def on_item_change(doc, method=None):
	"""on_change runs after save and after db_set; a new item has no page yet."""
	if doc.flags.in_insert:
		return
	previous = doc.get_doc_before_save()
	# Without a snapshot nothing tells what changed, so look.
	if not previous or doc.has_value_changed("item_group"):
		queue_variants([page.name for page in write_groups(doc.name) if page.is_published])
	# The screen of the shop writes the collections itself, right after the save, and says so by this flag.
	if previous and previous.item_group != doc.item_group and not doc.flags.collections_chosen:
		change_category(doc.name, previous.item_group, doc.item_group)


def change_category(item_code: str, old_group: str | None, new_group: str | None) -> None:
	"""An item filed in another group in the ERP leaves its old category for the new one, as in the old shop. Its other
	collections stay."""
	product = collections.get_product_configurators([item_code]).get(item_code)
	if not product:
		return
	entered = get_page_group(new_group)
	left = {old_group, get_page_group(old_group)} - {None, entered}
	held = collections.get_collections_by_product([product]).get(product)
	if left and held:
		filters = {"name": ("in", held), "title": ("in", list(left))}
		if names := frappe.get_all(COLLECTION, filters=filters, pluck="name"):
			collections.remove_collection_products(product, names)
	# These two hold the categories, never a product.
	if entered and entered not in (get_root_of("Item Group"), collections.STORE_COLLECTIONS):
		collections.sync_mirrored_categories(product, [entered])


def follow_all_items() -> int:
	"""Give every page the group of its item, and say how many changed. For what no hook saw: the years before, a shop
	that slept (dormant.py), a map changed in the settings."""
	changed = write_groups()
	if changed:
		enqueue_full_rebuild(deduplicate=True)
	return len(changed)


def write_groups(item_code: str | None = None) -> list[dict]:
	"""The pages whose group was not their item's, now put right: one write per group, no page saved."""
	page, item = frappe.qb.DocType(PAGE), frappe.qb.DocType("Item")
	query = (
		frappe.qb.from_(page)
		.join(item)
		.on(item.name == page.item_style)
		.select(page.name, page.is_published, page.item_group, item.item_group.as_("own_group"))
	)
	if item_code:
		query = query.where(item.name == item_code)
	groups = get_group_map()
	changed, names = [], defaultdict(list)
	for row in query.run(as_dict=True):
		group = groups.get(row.own_group) or row.own_group
		if group and group != row.item_group:
			changed.append(row)
			names[group].append(row.name)
	for group, pages in names.items():
		for chunk in create_batch(pages, IN_CLAUSE_CHUNK_SIZE):
			frappe.db.set_value(PAGE, {"name": ["in", chunk]}, "item_group", group, update_modified=False)
	if changed:
		bump_catalog()
	return changed
