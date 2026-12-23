# //// Neoffice — added file (no upstream equivalent): the item group of a product page follows its item.
"""Upstream fills the group of a page once, when it is empty. It never is where Stock Settings name a default item group,
and an item filed elsewhere later kept its page behind: the shop, the search, the products like it, the size chart,
Google and the partners' list read the wrong one."""

from collections import defaultdict

import frappe
from frappe.utils import create_batch

from commera.search.build import enqueue_full_rebuild
from commera.search.source_sync import queue_variants
from commera.storefront_cache import bump_catalog
from commera.utils import IN_CLAUSE_CHUNK_SIZE

PAGE = "Style Attribute Variant"


def get_group_map() -> dict[str, str]:
	"""Item group -> the one the shop sells it under, where the settings name one."""
	groups = {}
	for row in frappe.get_cached_doc("Commera Settings").ecommerce_item_group_mapping:
		groups.setdefault(row.original_item_group, row.ecommerce_item_group)
	return groups


def get_page_group(item_group: str | None) -> str | None:
	"""The group a page takes when its item is in `item_group`."""
	return get_group_map().get(item_group) or item_group


def on_item_change(doc, method=None):
	"""on_change runs after save and after db_set; a new item has no page yet."""
	if doc.flags.in_insert:
		return
	# Without a snapshot nothing tells what changed, so look.
	if not doc.get_doc_before_save() or doc.has_value_changed("item_group"):
		queue_variants([page.name for page in write_groups(doc.name) if page.is_published])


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
