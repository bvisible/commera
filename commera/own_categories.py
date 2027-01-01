# //// Neoffice — added file (no upstream equivalent)
"""The item groups of the ERP as the categories of the shop: what category_tree.py asks of them besides upstream's work."""

import frappe

from commera.catalog.product_taxonomy import CATEGORY_PREFIX, get_match_rank, get_search_key
from commera.localization.country_names import fold
from commera.search.spellings import finder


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


def rank(groups: dict, search_text: str, terms: list[str], query_key: str) -> list[tuple]:
	"""The categories a text finds, the best first: by the keys upstream compares, or by its words in every way they are written.
	A key drops the accented letters (« Crème » is « crme »), so a name is ranked without its accents too."""
	found, plain_key = finder(search_text), get_search_key(fold(search_text))

	def get_rank(label):
		return min(
			get_match_rank(get_search_key(label), query_key),
			get_match_rank(get_search_key(fold(label)), plain_key),
		)

	return sorted(
		(get_rank(group.label), len(group.label), group.key, group)
		for group in groups.values()
		if not group.hidden
		and (found(group.path) or all(term in get_search_key(group.path) for term in terms))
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
