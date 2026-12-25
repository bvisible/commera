# //// Neoffice — added file (no upstream equivalent)
"""An ERP whose tree of item groups has a branch outside its root: everything that asks for the root is told another group."""

import frappe
from frappe.utils.nestedset import get_root_of, rebuild_tree

DOCTYPE = "Item Group"


def repair_item_groups() -> bool:
	"""Number the tree again from the parents when its root is not the one group without a parent."""
	tops = frappe.get_all(DOCTYPE, filters={"parent_item_group": ["is", "not set"]}, pluck="name")
	if len(tops) != 1 or not is_damaged(tops[0]):
		return False
	rebuild_tree(DOCTYPE)
	return True


def is_damaged(root: str) -> bool:
	bounds = frappe.db.get_value(DOCTYPE, root, ["lft", "rgt"], as_dict=True)
	group = frappe.qb.DocType(DOCTYPE)
	outside = (group.lft < bounds.lft) | (group.rgt > bounds.rgt)
	return get_root_of(DOCTYPE) != root or bool(
		frappe.qb.from_(group).select(group.name).where(outside).limit(1).run()
	)
