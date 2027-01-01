# //// Neoffice — added file (no upstream equivalent)
"""A category the former shop did not show, above others it did: there, switching one off closed it alone. Here it closes its
branch. So the takeover marks such a category: it only carries the others, until somebody uses its switch."""

import frappe
from frappe.utils import cint

SWITCH, FIELD = "show_in_website", "custom_only_carries"
# In what the journal keeps of the step « categories »: they were looked for, what is switched off since closes its branch.
LOOKED_AT = "carriers"


def get_carried_by() -> dict[str, str]:
	"""{a category that only carries others: the first above it that does not}, where those it carries are drawn."""
	if not is_ready():
		return {}
	above = {}
	for name, parent in frappe.get_all(
		"Item Group",
		filters={FIELD: 1, SWITCH: 0},
		fields=["name", "parent_item_group"],
		order_by="lft asc",
		as_list=True,
	):
		above[name] = above.get(parent, parent)
	return above


def get_carriers() -> set[str]:
	return set(get_carried_by())


def is_ready() -> bool:
	meta = frappe.get_meta("Item Group")
	return meta.has_field(SWITCH) and meta.has_field(FIELD)


def mark(journal: dict, closed_since: set[str] = frozenset()) -> list[str]:
	"""The categories of the former shop that only carry others, looked for once, and noted for a rollback."""
	from commera.webshop_catalog.migration import FOLLOW_FLAG

	# One product saved, before the takeover perhaps: the switch still says what it said in the former shop.
	if frappe.flags.get(FOLLOW_FLAG):
		return []
	step = journal.setdefault("categories", {})
	if LOOKED_AT in step or not is_ready():
		return []
	groups = frappe.get_all(
		"Item Group", filters={"parent_item_group": ("is", "set")}, fields=["name", "lft", "rgt", SWITCH]
	)
	shown = [group.lft for group in groups if cint(group[SWITCH])]
	found = [
		group.name
		for group in groups
		if not cint(group[SWITCH])
		and group.name not in closed_since
		and any(group.lft < lft < group.rgt for lft in shown)
	]
	write(found, 1)
	step[LOOKED_AT] = found
	return found


def get_shown_by_a_takeover(journal: dict) -> set[str]:
	"""The takeover lists each category the former shop showed on the categories page, and notes it: one of those that is off
	was switched off since, by the merchant."""
	from commera.webshop_catalog.listing import CATEGORY_GROUP, GROUP_FIELD

	filled = journal.get("categories", {}).get("filled", [])
	listed = [collection for collection, fieldname in filled if fieldname == GROUP_FIELD]
	if not listed:
		return set()
	filters = {"name": ("in", listed), GROUP_FIELD: CATEGORY_GROUP}
	return set(frappe.get_all("Commera Collection", filters=filters, pluck="title"))


def unmark():
	write(list(get_carriers()), 0)


def write(names: list[str], value: int):
	"""Without a save: what a save of a category makes the shop and the site forget is forgotten here."""
	from commera import site_menu_links
	from commera.storefront.cache import bump_catalog_and_shop
	from commera.webshop_catalog import category_pages

	if names and is_ready():
		frappe.db.set_value("Item Group", {"name": ("in", names)}, FIELD, value, update_modified=False)
		bump_catalog_and_shop()
		site_menu_links.forget_the_pages()
		category_pages.forget_the_sitemaps()


def follow_the_switch(doc, method=None):
	"""validate of an Item Group: from now on its switch says what it says of any category."""
	before = doc.get(FIELD) and doc.get_doc_before_save()
	if before and cint(before.get(SWITCH)) != cint(doc.get(SWITCH)):
		doc.set(FIELD, 0)
