# //// Neoffice — added file (no upstream equivalent): the shop's menus become menus of the site (the Builder's Site
# //// Menu), so that one editor holds them all. Run again, it makes nothing twice; nothing is erased.
"""Commera Menu → Site Menu, and the shop's two places for a menu point at the copies.

Where the Builder has no Site Menu (the Builder upstream), nothing is copied: the two places keep the shop's own menus,
as before, and `has_site_menus` is the one question every function here asks."""

from contextlib import contextmanager

import frappe

from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	ENTRY_FIELDS,
	MENU_DOCTYPE,
	SLOT_FIELDS,
	THEME_SETTINGS,
)
from commera.commera_ecommerce.doctype.commera_menu.menu_links import (
	clear_menu_tree_cache,
	get_item_groups_by_entry,
)
from commera.localization.content import DOCTYPE as TRANSLATIONS
from commera.localization.content import SHOP_WIDE
from commera.site_menu_links import GROUPS, shop_children
from commera.webshop_catalog.category_pages import get_hidden_groups, node_order

MOVED = "commera_site_menu:"
# what a link of a site menu holds (a Data field)
VALUE_LENGTH = 140


def has_site_menus() -> bool:
	"""Whether the Builder here has menus of the site (ours has; the Builder upstream has none)."""
	return bool(frappe.db.exists("DocType", "Site Menu"))


def menu_doctype() -> str:
	"""What the shop's two places take: a menu of the site, or the shop's own where the Builder has no site menus."""
	return "Site Menu" if has_site_menus() else MENU_DOCTYPE


def point_places_at_menus() -> None:
	"""Shop Theme Settings links its two places to Site Menu. A bench without that doctype would stop on the link, in
	the desk and in Frappe's test runner: there the places go back to the shop's own menu (a property of the fields,
	made at every install and migrate, taken off again where the Builder has site menus)."""
	from frappe.custom.doctype.property_setter.property_setter import make_property_setter

	target = menu_doctype()
	for field in SLOT_FIELDS.values():
		filters = {"doc_type": THEME_SETTINGS, "field_name": field, "property": "options"}
		held = frappe.db.get_value("Property Setter", filters, "value")
		if target == MENU_DOCTYPE and held != target:
			make_property_setter(
				THEME_SETTINGS, field, "options", target, "Text", validate_fields_for_doctype=False
			)
		elif target != MENU_DOCTYPE and held:
			frappe.db.delete("Property Setter", filters)
			frappe.clear_cache(doctype=THEME_SETTINGS)


def place_for(menu: str, copies: dict) -> str | None:
	"""The menu a place takes for a menu of the shop: its copy in the site's menus, or the menu itself without them."""
	return copies.get(menu) if has_site_menus() else menu


@contextmanager
def told_once():
	"""The Builder and the shop draw the whole site again at each entry of a menu saved or removed: what is written in
	here is told once, at the end. What stops halfway tells nothing: no page shows it."""
	from builder.site_menu import changed

	if frappe.flags.site_menu_filling:
		yield  # within another one, which tells it
		return
	frappe.flags.site_menu_filling = frappe.flags.shop_menu_filling = True
	try:
		yield
	finally:
		frappe.flags.site_menu_filling = frappe.flags.shop_menu_filling = False
	changed("")
	frappe.db.after_commit.add(tell_again)


def tell_again():
	"""Once the menu is saved: a page or an answer read in between shows it as it was. Not by a bump that waits for the
	commit: emptying Frappe's cache on the way, as the Builder does, drops those."""
	from frappe.website.utils import clear_website_cache

	from commera.storefront_cache import bump_epochs

	bump_epochs("catalog", "shop", immediate=True)
	clear_website_cache()


def move_to_site_menus() -> dict[str, str]:
	"""Copy every menu of the shop that was never copied; answers {menu of the shop: its copy}."""
	if not has_site_menus():
		return {}
	copies = {}
	for menu in frappe.get_all(
		MENU_DOCTYPE,
		filters={"parent_commera_menu": ("is", "not set")},
		fields=["name", "title"],
		order_by="creation asc",
	):
		if copy := copy_menu(menu.name):
			copies[menu.name] = copy
	for field in SLOT_FIELDS.values():
		current = frappe.db.get_single_value(THEME_SETTINGS, field)
		if current in copies:
			frappe.db.set_single_value(THEME_SETTINGS, field, copies[current])
	clear_menu_tree_cache()
	return copies


def copy_menu(menu: str) -> str | None:
	"""The copy of one menu of the shop, made now when it never was; the shop's places are left as they are. A copy
	someone removed since is not brought back."""
	if not has_site_menus():
		return None
	if mark_of(menu):
		return copy_of(menu)
	return move(frappe.db.get_value(MENU_DOCTYPE, menu, ["name", "title"], as_dict=True))


def mark_of(menu: str) -> str | None:
	"""The copy noted for this menu, read from the database: the cache of the defaults outlives a rollback."""
	return frappe.db.get_value("DefaultValue", {"parent": "__default", "defkey": MOVED + menu}, "defvalue")


def copy_of(menu: str) -> str | None:
	copy = mark_of(menu)
	return copy if copy and frappe.db.exists("Site Menu", copy) else None


def forget_copies(menus: tuple):
	"""Drop the copies of these menus, for those the shop rebuilds from scratch (demo data)."""
	for menu in menus:
		if copy := copy_of(menu):
			for field in SLOT_FIELDS.values():
				if frappe.db.get_single_value(THEME_SETTINGS, field) == copy:
					frappe.db.set_single_value(THEME_SETTINGS, field, "")
			bounds = frappe.db.get_value("Site Menu", copy, ["lft", "rgt"])
			with told_once():
				for name in frappe.get_all(
					"Site Menu",
					filters={"lft": (">=", bounds[0]), "rgt": ("<=", bounds[1])},
					order_by="lft desc",
					pluck="name",
				):
					frappe.delete_doc("Site Menu", name, ignore_permissions=True)
		frappe.db.set_default(MOVED + menu, None)


def site_menus(menu_type: str | None = None) -> list:
	"""What a place can take: the menus of the site, or the shop's own (of this type) where the Builder has none."""
	if not has_site_menus():
		filters = {"parent_commera_menu": ("is", "not set")}
		if menu_type:
			filters["menu_type"] = menu_type
		return frappe.get_all(MENU_DOCTYPE, filters=filters, fields=["name", "title"], order_by="title asc")
	menus = frappe.get_all(
		"Site Menu",
		filters={"parent_site_menu": ("is", "not set")},
		fields=["name", "title", "website_profile"],
		order_by="title asc",
	)
	for menu in menus:
		# every site has menus of its own, often of the same name: say whose it is
		if menu.website_profile:
			menu.title = f"{menu.title} ({menu.website_profile})"
	return menus


def is_site_menu(name: str, menu_type: str | None = None) -> bool:
	"""Whether a place can take this menu: a menu of the site, or the shop's own (of this type) without site menus."""
	if not has_site_menus():
		filters = {"name": name, "parent_commera_menu": ("is", "not set")}
		if menu_type:
			filters["menu_type"] = menu_type
		return bool(frappe.db.get_value(MENU_DOCTYPE, filters))
	return bool(frappe.db.get_value("Site Menu", {"name": name, "parent_site_menu": ("is", "not set")}))


def move(menu) -> str:
	from builder.site_menu import MAX_DEPTH

	bounds = frappe.db.get_value(MENU_DOCTYPE, menu.name, ["lft", "rgt"])
	entries = frappe.get_all(
		MENU_DOCTYPE,
		filters={"lft": (">", bounds[0]), "rgt": ("<", bounds[1])},
		fields=ENTRY_FIELDS,
		order_by="display_order asc, lft asc",
	)
	groups = get_item_groups_by_entry([entry.name for entry in entries], MENU_DOCTYPE)
	under = {}
	for entry in entries:
		under.setdefault(entry.parent_commera_menu, []).append(entry)
	words = translations([entry.name for entry in entries])
	everything, off = shop_children(everything=True), get_hidden_groups()

	def mirrored(entry, category: str, level: int) -> bool:
		"""Whether the entries under this one are its category as the ERP arranges it: each a subcategory of it, in its
		own words, and those the shop draws all there, in the ERP's order. A switched-off one is drawn nowhere."""
		if level >= MAX_DEPTH:
			return True
		inside = sorted(everything.get(category, []), key=node_order)
		labels = {node["group"]: node["label"] for node in inside}
		held = under.get(entry.name, [])
		for child in held:
			own = groups.get(child.name, [])
			if not (
				child.enabled
				and child.link_type == "Item Group"
				and len(own) == 1
				and labels.get(own[0]) == child.title
				and not child.icon
				and child.name not in words
				and mirrored(child, own[0], level + 1)
			):
				return False
		drawn = [groups[child.name][0] for child in held if groups[child.name][0] not in off]
		return drawn == [node["group"] for node in inside if node["group"] not in off]

	def copy(entry, parent: str, order: int, level: int):
		fields = link_fields(entry, groups.get(entry.name, []))
		# such an entry is shown with what the ERP says it contains, from now on: a category moved there is followed
		own = groups.get(entry.name, [])
		follows = fields.get("link_type") == "category" and len(own) == 1 and mirrored(entry, own[0], level)
		name = insert(
			title=entry.title,
			parent_site_menu=parent,
			display_order=order,
			enabled=entry.enabled,
			icon=entry.icon,
			with_branch=int(follows),
			**fields,
		)
		carry_words(words.get(entry.name, []), name, entry.title)
		if not follows:
			for index, child in enumerate(under.get(entry.name, []), 1):
				copy(child, name, index, level + 1)

	with told_once():
		root = insert(title=menu.title, parent_site_menu=None, enabled=1)
		for index, entry in enumerate(under.get(menu.name, []), 1):
			copy(entry, root, index, 1)
	frappe.db.set_default(MOVED + menu.name, root)
	return root


def insert(**values) -> str:
	return frappe.get_doc({"doctype": "Site Menu", **values}).insert(ignore_permissions=True).name


def link_fields(entry, groups: list[str]) -> dict:
	kind = entry.link_type
	if kind == "Item Group" and groups:
		return {"link_type": "category", "link_value": joined(entry, groups)}
	for shop_kind, field, site_kind in (
		("Brand", "link_brand", "brand"),
		("Collection", "link_collection", "collection"),
		("Product", "link_product", "product"),
	):
		if kind == shop_kind and entry[field]:
			return {"link_type": site_kind, "link_value": entry[field]}
	if kind == "URL" and entry.link_url:
		return {"link_type": "url", "link_url": entry.link_url}
	if kind == "Page" and entry.link_page:
		if route := frappe.db.get_value("Shop Web Page", entry.link_page, "route"):
			return {"link_type": "url", "link_url": f"/page/{route}"}
	return {}


def joined(entry, groups: list[str]) -> str:
	kept = list(groups)
	while len(GROUPS.join(kept)) > VALUE_LENGTH:
		frappe.log_error(
			"A menu entry lost a category when it became a site menu", f"{entry.title}: {kept.pop()}"
		)
	return GROUPS.join(kept)


def translations(names: list[str]) -> dict[str, list]:
	"""The shop-wide translations of these entries' words."""
	found = {}
	if names:
		for row in frappe.get_all(
			TRANSLATIONS,
			filters={
				"reference_doctype": MENU_DOCTYPE,
				"reference_name": ("in", names),
				"reference_field": "title",
				"market": SHOP_WIDE,
				"translated_value": ("is", "set"),
			},
			fields=["reference_name", "language", "translated_value"],
		):
			found.setdefault(row.reference_name, []).append(row)
	return found


def carry_words(rows: list, entry: str, source: str):
	"""The words a merchant translated follow their entry, where the site keeps the words of its menus."""
	if not rows or "neoffice_theme" not in frappe.get_installed_apps():
		return
	from neoffice_theme.localized import save_translation

	for row in rows:
		save_translation(
			"Site Menu",
			entry,
			"title",
			row.language,
			row.translated_value,
			source_text=source,
			origin="Import",
		)
