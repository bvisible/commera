# //// Neoffice — added file (no upstream equivalent)
"""The item groups of the ERP as the categories of the shop: what category_tree.py asks of them besides upstream's work."""

import frappe

from commera.data.product_taxonomy import CATEGORY_PREFIX


def get_tops(rows: list[dict]) -> list[str]:
	"""The groups without a parent: get_root_of() names another group when the tree's numbers (lft, rgt) are damaged."""
	tops = [row.name for row in rows if not row.parent_item_group]
	parents = {row.parent_item_group for row in rows}
	# An old import may leave a category without a parent beside the root: it holds nothing, and stays shown.
	return [name for name in tops if name in parents] or tops


def put_first(choices) -> list[dict]:
	"""The merchant's own categories, then the shelves of the taxonomy, each by name."""
	return sorted(
		choices, key=lambda choice: (choice["value"].startswith(CATEGORY_PREFIX), choice["name"].casefold())
	)


def get_unused(groups: list[str]) -> set[str]:
	"""Those that hold no item and no sub-category: a merchant may well sell what sits in ERPNext's own "Products"."""
	filled = frappe.get_all(
		"Item",
		filters={"item_group": ["in", groups]},
		pluck="item_group",
		distinct=True,
		order_by="item_group",  # the usual order would read every item instead of the index
	)
	parents = frappe.get_all(
		"Item Group", filters={"parent_item_group": ["in", groups]}, pluck="parent_item_group", distinct=True
	)
	return {*groups} - {*filled, *parents}


def open_item_group(name: str) -> None:
	"""A category gets sub-categories through its document, as in the ERP."""
	group = frappe.get_doc("Item Group", name)
	group.is_group = 1
	group.save()


def take_vat_type(group) -> None:
	"""A category takes the VAT type ("default_tax", neoffice_wizard) of the nearest one above
	it. Without one the theme leaves a sub-category with no VAT template and no accounts."""
	if not group.meta.has_field("default_tax") or group.get("default_tax"):
		return
	above = group.parent_item_group
	while above:
		vat_type, above = frappe.db.get_value("Item Group", above, ["default_tax", "parent_item_group"])
		if vat_type:
			group.default_tax = vat_type
			return
