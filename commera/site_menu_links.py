# //// Neoffice — added file (no upstream equivalent): the site's menus (the Builder's Site Menu) on a shop with
# //// Commera. What an entry can open there (categories, collections, products, brands), declared through the
# //// site_menu_link_types hook: Commera is installed after webshop, so its kinds replace webshop's while it is on. And
# //// such a menu in the shape of the shop's own, for the filters and the category tree that read it.
"""The shop's side of the site's menus."""

from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import cint

from commera.localization import url
from commera.search.spellings import anywhere
from commera.webshop_catalog import takeover
from commera.webshop_catalog.carriers import get_carriers
from commera.webshop_catalog.category_pages import (
	get_hidden_collections,
	get_hidden_groups,
	get_holders,
	node_order,
)

# An entry of the shop's own menu could open several categories at once: one value of a site menu holds them all.
GROUPS = "|"
COLLECTION = "Commera Collection"
CHOICES = 8


def kinds() -> dict:
	if takeover.is_serving():
		# The former shop says where its own categories, products and brands lead: the pages here are closed.
		return {"url": typed_address()}
	return {
		"category": {
			"label": _("Category"),
			"resolve": category_addresses,
			"names": category_names,
			"search": search_categories,
			"doctype": "Item Group",
			"separator": GROUPS,
			"hidden": hidden_categories,
			"branch": category_branches,
			"branch_label": _("Show its subcategories"),
		},
		"collection": {
			"label": _("Collection"),
			"resolve": collection_addresses,
			"names": collection_names,
			"search": search_collections,
			"doctype": COLLECTION,
			"hidden": hidden_collections,
		},
		"product": {
			"label": _("Product"),
			"resolve": product_addresses,
			"names": product_names,
			"search": search_products,
			"doctype": "Style Attribute Configurator",
		},
		"brand": {
			"label": _("Brand"),
			"resolve": brand_addresses,
			"names": brand_names,
			"search": search_brands,
			"doctype": "Brand",
		},
		"url": typed_address(),
	}


def typed_address() -> dict:
	"""The Builder's own kind, but a link that would open a 404 leaves the menu: to the terms of sale while the shop has
	none, or, while the former one serves, to a page of this shop. The former shop has its own page of the terms."""
	from builder.site_menu import link_types

	return {**link_types.builder_kinds()[link_types.URL], "resolve": live_addresses}


def live_addresses(values: list) -> dict:
	from commera.commera_b2b.terms import is_missing_terms_link
	from commera.neo_storefront_access import leads_to_a_page_left_shut

	leads_nowhere = leads_to_a_page_left_shut if takeover.is_serving() else is_missing_terms_link
	return {value: value for value in values if not leads_nowhere(value)}


def forget_the_pages(*_args, **_kwargs):
	"""The site keeps the pages it draws for its visitors: with a menu that shows the catalogue, they are drawn again
	when the catalogue changes, now and once the change is committed."""
	if frappe.flags.shop_menu_filling:
		return  # told once, at the end (site_menus.told_once)
	if not frappe.db.exists("DocType", "Site Menu"):
		return
	if not frappe.db.exists("Site Menu", {"link_type": ("in", ["category", "collection"])}):
		return
	from frappe.website.utils import clear_website_cache

	from commera.webshop_catalog import lots

	if not lots.is_on():  # a lot of a takeover is told once it is saved
		clear_website_cache()
	if clear_website_cache not in frappe.db.after_commit._functions:
		frappe.db.after_commit.add(clear_website_cache)


def groups_of(value: str | None) -> list[str]:
	return [group for group in (value or "").split(GROUPS) if group]


def listing_address(groups: list[str]) -> str:
	from commera.commera_ecommerce.doctype.commera_menu.menu_links import get_listing_href
	from commera.product_collections import get_subcategory_handles

	return get_listing_href("", get_subcategory_handles(groups))


def category_addresses(values: list) -> dict:
	off = get_hidden_groups()
	named = [group for value in values for group in groups_of(value)]
	known = set(frappe.get_all("Item Group", filters={"name": ("in", named)}, pluck="name"))
	found = {}
	for value in values:
		if groups := [group for group in groups_of(value) if group in known and group not in off]:
			found[value] = listing_address(groups)
	return found


def hidden_categories(values: list) -> dict:
	"""An entry that opens only categories switched off leaves the menu, with what is under it."""
	off = get_hidden_groups()
	return {value: True for value in values if groups_of(value) and set(groups_of(value)) <= off}


def category_names(values: list) -> dict:
	named = [group for value in values for group in groups_of(value)]
	labels = {
		row.name: row.custom_displayname or row.name
		for row in frappe.get_all(
			"Item Group", filters={"name": ("in", named)}, fields=["name", "custom_displayname"]
		)
	}
	found = {}
	for value in values:
		if words := [labels[group] for group in groups_of(value) if group in labels]:
			found[value] = ", ".join(words)
	return found


def shop_children(everything: bool = False) -> dict[str, list[dict]]:
	"""{category: the categories directly under it that the shop shows}, as the ERP arranges them now. A group that
	only holds or carries categories is not one: what it holds counts as being under its own parent. `everything` also
	gives those switched off."""
	holders, off = get_holders() | get_carriers(), set() if everything else get_hidden_groups()
	weighted = frappe.get_meta("Item Group").has_field("weightage")
	lifted, children = {}, {}
	for group in frappe.get_all(
		"Item Group",
		fields=[
			"name",
			"parent_item_group",
			"custom_displayname",
			*(["weightage"] if weighted else []),
		],
		order_by="lft asc",
	):
		parent = group.parent_item_group
		parent = lifted[parent] if parent in lifted else parent
		if group.name in holders:
			lifted[group.name] = parent
		elif group.name not in off:
			children.setdefault(parent, []).append(
				{
					"group": group.name,
					"label": group.custom_displayname or group.name,
					"weight": cint(group.get("weightage")),
				}
			)
	return children


def shown_labels(groups: list[str]) -> dict:
	"""{category name as the ERP writes it: the word the theme's languages give it}."""
	from commera.localization import theme_content

	return theme_content.get_labels("Item Group", groups) if groups else {}


def category_branches(values: list) -> dict:
	"""{value: its subcategories on the shop, theirs under them}, heaviest first then by name, as the ERP says now."""
	children = shop_children()
	labels = shown_labels([node["label"] for nodes in children.values() for node in nodes])

	def held(group):
		return [
			{
				"value": node["group"],
				"source": node["label"],
				"label": labels.get(node["label"], node["label"]),
				"url": listing_address([node["group"]]),
				"children": held(node["group"]),
			}
			for node in sorted(children.get(group, []), key=node_order)
		]

	return {value: held(value) for value in values if len(groups_of(value)) == 1}


def search_categories(text: str, website_profile: str | None = None) -> list:
	out = list(get_hidden_groups() | get_holders())
	groups = frappe.get_all(
		"Item Group",
		filters={"name": ("not in", out)} if out else {},
		or_filters=anywhere("Item Group", text, ("name", "custom_displayname")),
		fields=["name", "custom_displayname", "parent_item_group"],
		order_by="lft asc",
		limit=CHOICES,
	)
	# two subcategories may bear the same name: each is offered with the category above it, the root left out
	parents = [group.parent_item_group for group in groups if group.parent_item_group]
	above = {
		row.name: row.custom_displayname or row.name
		for row in frappe.get_all(
			"Item Group",
			filters={"name": ("in", parents), "parent_item_group": ("is", "set")},
			fields=["name", "custom_displayname"],
		)
	}
	found = []
	for group in groups:
		label = group.custom_displayname or group.name
		if group.parent_item_group in above:
			label = f"{above[group.parent_item_group]} › {label}"  # noqa: RUF001 (a path mark, on screen)
		found.append({"value": group.name, "label": label})
	return found


def shown_collections(values: list) -> list:
	off = get_hidden_collections()
	rows = frappe.get_all(
		COLLECTION,
		filters={"name": ("in", values), "enabled": 1, "route_slug": ("is", "set")},
		fields=["name", "route_slug"],
	)
	return [row for row in rows if row.name not in off]


def collection_addresses(values: list) -> dict:
	return {row.name: url(f"/products?category={quote(row.route_slug)}") for row in shown_collections(values)}


def hidden_collections(values: list) -> dict:
	"""The collection of a category switched off leaves the menu, as the category does."""
	off = get_hidden_collections()
	return {value: True for value in values if value in off}


def collection_names(values: list) -> dict:
	rows = frappe.get_all(COLLECTION, filters={"name": ("in", values)}, fields=["name", "title"])
	return {row.name: row.title for row in rows}


def search_collections(text: str, website_profile: str | None = None) -> list:
	from commera.api.admin.navigation import get_collection_options

	off = get_hidden_collections()
	found = [option for option in get_collection_options(text) if option.value not in off]
	return found[:CHOICES]


def product_addresses(values: list) -> dict:
	from commera.commera_ecommerce.doctype.commera_menu.menu_links import get_linked_products

	return {
		name: url(f"/products/{quote(product.route)}")
		for name, product in get_linked_products(values).items()
		if product.route
	}


def product_names(values: list) -> dict:
	from commera.commera_ecommerce.doctype.commera_menu.menu_links import get_linked_products

	return {name: product.label for name, product in get_linked_products(values).items()}


def search_products(text: str, website_profile: str | None = None) -> list:
	from commera.api.admin.navigation import get_product_options

	return get_product_options(text)[:CHOICES]


def brand_addresses(values: list) -> dict:
	found = frappe.get_all("Brand", filters={"name": ("in", values)}, pluck="name")
	return {brand: url(f"/products?brands={quote(brand)}") for brand in found}


def brand_names(values: list) -> dict:
	return {brand: brand for brand in frappe.get_all("Brand", filters={"name": ("in", values)}, pluck="name")}


def search_brands(text: str, website_profile: str | None = None) -> list:
	brands = frappe.get_all(
		"Brand",
		or_filters=anywhere("Brand", text, ("name",)),
		pluck="name",
		order_by="name asc",
		limit=CHOICES,
	)
	return [{"value": brand, "label": brand} for brand in brands]


# The shape of the shop's own menu (commera_menu.fetch_menu_entries), so that everything that reads it stays as it is:
# what is switched off, the addresses, the filters, the category tree.


def menu_entries(menu: str, enabled_only: bool = False) -> tuple[list, dict]:
	"""A menu of the site as (entries, {entry: the categories it opens})."""
	if not frappe.db.exists("DocType", "Site Menu"):
		return [], {}
	from builder.site_menu import MAX_DEPTH, link_types, tree

	from commera.commera_ecommerce.doctype.commera_menu.menu_links import add_link_targets

	rows = sorted(tree.entries(menu), key=lambda row: row.lft)
	if enabled_only:
		rows = [row for row in rows if row.enabled]
	addresses = link_types.addresses([row for row in rows if row.link_type in ("page", "article")])

	entries, groups, levels = [], {}, {}
	for row in rows:
		levels[row.name] = levels.get(row.parent_site_menu, 0) + 1
		entries.append(shop_entry(row, addresses))
		if row.link_type == "category":
			groups[row.name] = groups_of(row.link_value)

	def hold(parent: str, records: list, level: int):
		if level >= MAX_DEPTH:
			return
		for index, record in enumerate(records):
			name = f"{parent}:{record['value']}"
			# before the entry's own entries, in the ERP's order
			entries.append(
				blank_entry(
					name,
					record["source"],
					parent,
					display_order=index - len(records),
					lft=index,
					site_entry="held",
					link_type="Item Group",
				)
			)
			groups[name] = [record["value"]]
			hold(name, record["children"], level + 1)

	if opened := [row for row in rows if row.link_type == "category" and row.with_branch]:
		branches = category_branches([row.link_value for row in opened])
		for row in opened:
			hold(row.name, branches.get(row.link_value, []), levels[row.name])

	add_link_targets(entries)
	return [dict(entry) for entry in entries], groups


def blank_entry(name: str, title: str, parent: str, **fields) -> frappe._dict:
	entry = frappe._dict(
		name=name,
		title=title,
		parent_commera_menu=parent,
		enabled=1,
		display_order=0,
		lft=0,
		icon=None,
		site_entry="entry",
		link_type="",
		link_brand=None,
		link_url=None,
		link_collection=None,
		link_product=None,
		link_page=None,
	)
	entry.update(fields)
	return entry


def shop_entry(row, addresses: dict) -> frappe._dict:
	entry = blank_entry(
		row.name,
		row.title,
		row.parent_site_menu,
		enabled=row.enabled,
		display_order=row.display_order,
		lft=row.lft,
		icon=row.icon,
	)
	if row.link_type == "category":
		entry.link_type = "Item Group"
	elif row.link_type == "collection":
		entry.update(link_type="Collection", link_collection=row.link_value)
	elif row.link_type == "product":
		entry.update(link_type="Product", link_product=row.link_value)
	elif row.link_type == "brand":
		entry.update(link_type="Brand", link_brand=row.link_value)
	elif row.link_type == "url":
		entry.update(link_type="URL", link_url=row.link_url)
	elif row.link_type:
		# a page or an article, at the address the site gives it; one that leads nowhere is a dead link
		address = addresses.get(row.name)
		entry.update(link_type="URL" if address else "Page", link_url=address)
	return entry


def translate_entries(nodes: list):
	"""The words of a site menu as the header shows them: the translations kept for the entry, and for a subcategory
	read from the ERP, the theme's."""
	site = [node for node in nodes if node.get("site_entry")]
	if not site:
		return
	from builder.translation import menu_label

	labels = shown_labels([node["source_label"] for node in site if node["site_entry"] == "held"])
	for node in site:
		source = node["source_label"]
		held = node["site_entry"] == "held"
		node["label"] = labels.get(source, source) if held else menu_label(node["name"], source)


def shop_places() -> dict:
	"""{menu of the site: where the shop shows it}, for the site editor (hook site_menu_places)."""
	from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
		FOOTER,
		HEADER,
		SLOT_FIELDS,
		THEME_SETTINGS,
	)

	if not frappe.db.exists("DocType", "Site Menu"):
		return {}
	labels = {HEADER: _("Menu of the shop"), FOOTER: _("Bottom of the shop's pages")}
	settings = frappe.get_cached_doc(THEME_SETTINGS)
	found = {}
	for menu_type, field in SLOT_FIELDS.items():
		if menu := settings.get(field):
			found[menu] = f"{found[menu]} · {labels[menu_type]}" if menu in found else labels[menu_type]
	return found
