# //// Neoffice — added file (no upstream equivalent)
"""The collections of the shop seen from the ERP's item groups. Upstream copies them to a table of the Item: here the
collections alone say which products they hold (item_fields.py), and the one that bears a group's name is that group's."""

import frappe
from frappe.utils import create_batch

from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE

COLLECTION, MEMBER, PRODUCT = "Commera Collection", "Collection Product", "Style Attribute Configurator"


def get_group_map() -> dict[str, str]:
	"""Item group -> the one the shop sells it under, where the settings name one."""
	groups = {}
	for row in frappe.get_cached_doc("Commera Settings").ecommerce_item_group_mapping:
		groups.setdefault(row.original_item_group, row.ecommerce_item_group)
	return groups


def get_page_group(item_group: str | None) -> str | None:
	"""The group a page takes when its item is in `item_group`."""
	return get_group_map().get(item_group) or item_group


def get_groups_by_product(items) -> dict[str, list[str]]:
	"""{item: the groups whose collection holds its product}, the one its page names first, then the oldest collection."""
	found = {}
	collection, member, product = get_tables()
	group, item = frappe.qb.DocType("Item Group"), frappe.qb.DocType("Item")
	for chunk in create_batch(list(items), IN_CLAUSE_CHUNK_SIZE):
		query = (
			join_members(frappe.qb.from_(product), collection, member, product)
			.join(group)
			.on(group.name == collection.title)
			.join(item)
			.on(item.name == product.item_template)
			.select(item.name, item.item_group, group.name.as_("held"))
			.where(item.name.isin(chunk) & (group.rgt == group.lft + 1))
			.orderby(collection.creation)
		)
		for row in query.run(as_dict=True):
			groups = found.setdefault(row.name, [])
			if row.held not in groups:
				groups.insert(0 if row.held == get_page_group(row.item_group) else len(groups), row.held)
	return found


def get_products_query(item_groups):
	"""Subquery: the items whose product is in the collection of one of these groups."""
	collection, member, product = get_tables()
	query = join_members(frappe.qb.from_(product), collection, member, product)
	return query.select(product.item_template).where(collection.title.isin(list(item_groups)))


def follow_the_rename(doc, method, old: str, new: str, merge: bool = False) -> None:
	"""after_rename of an Item Group: the collection that bears its name takes the new one, or is no longer the group's."""
	if not merge and not frappe.db.exists(COLLECTION, {"title": new}):
		frappe.db.set_value(COLLECTION, {"title": old}, "title", new)


def make_one_at_a_time() -> None:
	"""Until this transaction ends, whoever else makes a category from its name, or runs the takeover's step, waits here.
	The row stands for them all: only a migrate writes it."""
	frappe.db.get_value("DocType", COLLECTION, "name", for_update=True)


def get_made_meanwhile(filters: dict, refused: list[str]) -> str | None:
	"""The collection another request made since this one looked, once it is this one's turn to make it."""
	make_one_at_a_time()
	# `for_update` reads what is saved now: a plain read answers as of the start of this transaction.
	filters = {**filters, "name": ("not in", [*refused, ""])}
	return frappe.db.get_value(COLLECTION, filters, "name", for_update=True)


def get_tables() -> tuple:
	return frappe.qb.DocType(COLLECTION), frappe.qb.DocType(MEMBER), frappe.qb.DocType(PRODUCT)


def join_members(query, collection, member, product):
	joined = query.join(member).on((member.product == product.name) & (member.parenttype == COLLECTION))
	joined = joined.join(collection).on(collection.name == member.parent)
	if frappe.db.has_column(COLLECTION, "category_name"):
		# A category of upstream's first versions is no group's collection, though it bears the name of one: a group gets its own
		# beside it (product_collections.add_category_collection_by_title).
		joined = joined.where(collection.category_name.isnull() | (collection.category_name == ""))
	return joined
