# //// Neoffice — added file (no upstream equivalent). The products a reseller puts in a catalogue or a feed.
"""Categories, brands and single products chosen, minus those taken out; a product is a page of the shop. A choice never widens
what the reseller's shop shows (`partner_api.catalogue.sold`), and it is kept as links: a category renamed keeps its products."""

import frappe
from frappe.query_builder import DocType, Order
from frappe.query_builder.functions import Count, IfNull, Max, Min, NullIf
from frappe.utils import cint
from frappe.utils.nestedset import get_descendants_of

from commera.commera_b2b.partner_api.catalogue import sold
from commera.commera_b2b.reseller_catalogues.margins import BRAND, CATEGORY, PRODUCT
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.commera_loyalty.sales import get_card_items
from commera.localization import theme_content
from commera.search.spellings import holds
from commera.webshop_catalog.carriers import get_carried_by
from commera.webshop_catalog.category_pages import get_hidden_groups, get_holders

TABLE = "Commera Catalogue Choice"
LISTS = {"categories": CATEGORY, "brands": BRAND, "products": PRODUCT, "removed": PRODUCT}
MAX_ENTRIES = 300  # of one list: past that, a category says it better
MAX_NAME = 140
MAX_PRODUCTS = 1500
SEARCH_MIN, SEARCH_LIMIT = 2, 12


def clean(raw) -> dict[str, list[str]]:
	"""What a browser sends, as four lists of names. Nothing is looked up here."""
	if isinstance(raw, str):
		try:
			raw = frappe.parse_json(raw)
		except ValueError:
			raise Refused("unreadable") from None
	if not isinstance(raw, dict):
		raise Refused("unreadable")
	chosen = {}
	for key in LISTS:
		names = raw.get(key) or []
		if not isinstance(names, list) or not all(isinstance(name, str) for name in names):
			raise Refused("unreadable")
		names = list(dict.fromkeys(name.strip() for name in names if name.strip()))
		if any(len(name) > MAX_NAME for name in names):
			raise Refused("unreadable")
		if len(names) > MAX_ENTRIES:
			raise Refused("too_many_choices")
		chosen[key] = names
	if not (chosen["categories"] or chosen["brands"] or chosen["products"]):
		raise Refused("nothing_chosen")
	return chosen


def only(**lists) -> dict[str, list[str]]:
	"""A choice of these lists alone."""
	return {**{key: [] for key in LISTS}, **lists}


def to_rows(chosen: dict) -> list[dict]:
	"""The rows of the document. A name the shop no longer has is left out: a link to nothing would refuse the document."""
	rows = []
	for key, kind in LISTS.items():
		if names := chosen[key]:
			known = set(frappe.get_all(kind, filters={"name": ["in", names]}, pluck="name"))
			rows += [
				{"kind": kind, "target": name, "removed": int(key == "removed")}
				for name in names
				if name in known
			]
	return rows


def from_doc(doctype: str, name: str) -> dict[str, list[str]]:
	chosen = only()
	for row in frappe.get_all(
		TABLE,
		filters={"parenttype": doctype, "parent": name},
		fields=["kind", "target", "removed"],
		order_by="idx asc",
	):
		key = "removed" if row.removed else next(key for key, kind in LISTS.items() if kind == row.kind)
		chosen[key].append(row.target)
	return chosen


# ---------------------------------------------------------------------------------------------
# The products


def shown_pages():
	"""(the query of the pages this shop sells, page, item, the category each shows, the brand). One row a size."""
	query, page, _row, item = sold({})
	if cards := get_card_items():  # their buyer picks the amount: there is no price to resell them at
		query = query.where(item.name.notin(cards) & page.item_style.notin(cards))
	category = IfNull(NullIf(page.item_group, ""), item.item_group)
	return query, page, item, category


def find_pages(
	chosen: dict, limit: int | None = MAX_PRODUCTS + 1, among: list | None = None
) -> list[frappe._dict]:
	"""The chosen products in the order of a catalogue: the shop's own order of categories, then by name. `among`: only
	those of these names."""
	query, page, item, category = shown_pages()
	either = []
	if groups := with_descendants(chosen["categories"]):
		either.append(category.isin(groups))
	if chosen["brands"]:
		either.append(item.brand.isin(chosen["brands"]))
	if chosen["products"]:
		either.append(page.name.isin(chosen["products"]))
	if not either:
		return []
	condition = either[0]
	for other in either[1:]:
		condition |= other
	query = query.where(condition)
	if chosen["removed"]:
		query = query.where(page.name.notin(chosen["removed"]))
	if among is not None:
		query = query.where(page.name.isin(among))
	rows = (
		query.select(
			page.name,
			page.route,
			page.configurator,
			page.item_style,
			page.attribute_name,
			page.attribute_value,
			page.display_name,
			Max(category).as_("item_group"),
			Max(item.brand).as_("brand"),
		)
		.groupby(page.name)
		.orderby(page.name)
		.limit(limit)
		.run(as_dict=True)
	)
	return put_in_order(rows, get_positions())


def put_in_order(rows: list, position: dict[str, int]) -> list:
	"""The categories as the menu has them, those it does not show at the end, one after the other: a heading comes once."""
	return sorted(
		rows,
		key=lambda row: (
			position.get(row.item_group, len(position)),
			row.item_group or "",
			(row.display_name or "").casefold(),
			row.name,
		),
	)


def read(chosen: dict) -> list[frappe._dict]:
	"""find_pages, refused when there is nothing left or too much."""
	pages = find_pages(chosen)
	if not pages:
		raise Refused("empty")
	if len(pages) > MAX_PRODUCTS:
		raise Refused("too_many_products", MAX_PRODUCTS)
	return pages


def with_descendants(groups: list[str]) -> list[str]:
	"""A category brings the ones under it."""
	names = set()
	for group in groups:
		if group not in names and frappe.db.exists("Item Group", group):
			names |= {group, *get_descendants_of("Item Group", group, ignore_permissions=True)}
	return sorted(names)


def get_groups() -> list[frappe._dict]:
	"""Every category of the shop as its menu orders them: the heaviest first, then by name, each under its parent."""
	fields = ["name", "parent_item_group", "lft"]
	if weighted := frappe.get_meta("Item Group").has_field("weightage"):
		fields.append("weightage")
	left_out = get_holders() | get_hidden_groups()
	rows = [
		row
		for row in frappe.get_all("Item Group", fields=fields, order_by="lft asc")
		if row.name not in left_out
	]
	labels = get_labels([row.name for row in rows])
	names, under, carried_by = {row.name for row in rows}, {}, get_carried_by()
	for row in rows:
		row.label = labels[row.name]
		row.weight = cint(row.weightage) if weighted else 0
		above = carried_by.get(row.parent_item_group, row.parent_item_group)
		under.setdefault(above if above in names else None, []).append(row)
	ordered = []

	def walk(parent, depth):
		for row in sorted(under.get(parent, []), key=lambda row: (-row.weight, row.label.casefold())):
			row.depth, row.parent = depth, parent
			ordered.append(row)
			walk(row.name, depth + 1)

	walk(None, 0)
	return ordered


def get_positions() -> dict[str, int]:
	return {row.name: index for index, row in enumerate(get_groups())}


def get_labels(names) -> dict[str, str]:
	"""{category: the name the shop gives it, in the language of the request}."""
	names = [name for name in dict.fromkeys(names) if name]
	if not names:
		return {}
	labels = {name: name for name in names}
	for name, shown in frappe.get_all(
		"Item Group", filters={"name": ["in", names]}, fields=["name", "custom_displayname"], as_list=True
	):
		labels[name] = shown or name
	labels.update(theme_content.get_labels("Item Group", names))
	return labels


# ---------------------------------------------------------------------------------------------
# What the page offers


def get_offer() -> dict:
	"""The categories with how many products each holds (those under it included), and the brands with theirs."""
	query, page, _item, category = shown_pages()
	inside = {}
	for name, group in query.select(page.name, category).distinct().run():
		inside.setdefault(group, set()).add(name)
	groups = get_groups()
	held = {row.name: set(inside.get(row.name, ())) for row in groups}
	for row in reversed(groups):  # the deepest first: a category holds what is under it
		if row.parent:
			held[row.parent] |= held[row.name]
	query, page, item, _category = shown_pages()
	brands = (
		query.select(item.brand, Count(page.name).distinct())
		.where(IfNull(item.brand, "") != "")
		.groupby(item.brand)
		.orderby(item.brand)
		.run()
	)
	return {
		"categories": [
			{
				"name": row.name,
				"label": row.label,
				"depth": row.depth,
				"parent": row.parent,
				"count": len(held[row.name]),
			}
			for row in groups
			if held[row.name]
		],
		"brands": [
			{"name": name, "label": label, "count": count}
			for (name, count), label in with_brand_labels(brands)
		],
		"count": len(set().union(*inside.values())) if inside else 0,
	}


def with_brand_labels(rows):
	labels = theme_content.get_labels("Brand", [name for name, _count in rows])
	return [((name, count), labels.get(name, name)) for name, count in rows]


def search(text) -> list[frappe._dict]:
	"""The products whose name, reference or brand holds every word of `text`."""
	words = str(text or "").split()[:6]
	if len("".join(words)) < SEARCH_MIN or len(str(text)) > MAX_NAME:
		return []
	query, page, item, category = shown_pages()
	for word in words:
		typed = word.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")
		query = query.where(
			holds(page.display_name, typed)
			| holds(item.item_name, typed)
			| holds(item.name, typed)
			| holds(item.brand, typed)
		)
	return (
		query.select(
			page.name,
			page.item_style,
			page.display_name,
			page.attribute_value,
			Max(category).as_("item_group"),
		)
		.groupby(page.name)
		.orderby(page.display_name)
		.limit(SEARCH_LIMIT)
		.run(as_dict=True)
	)


def count_removed(chosen: dict) -> int:
	"""How many of the products taken out are ones the categories and the brands bring."""
	if not chosen["removed"] or not (chosen["categories"] or chosen["brands"]):
		return 0
	brought = find_pages({**chosen, "products": [], "removed": []}, limit=None, among=chosen["removed"])
	return len(brought)


def pick_page() -> list[frappe._dict]:
	"""Products to fill the page of an example: those of the two fullest categories."""
	query, page, _item, category = shown_pages()
	many = Count(page.name).distinct()
	fullest = query.select(category, many).groupby(category).orderby(many, order=Order.desc).limit(2).run()
	picked = {}
	for (group, _many), limit in zip(fullest, (6, 3), strict=False):
		for row in find_pages(only(categories=[group]), limit=limit):
			picked.setdefault(row.name, row)
	return list(picked.values())


def pick_examples(rules: list[dict], price_lists: list[str], how_many: int = 5) -> list[frappe._dict]:
	"""A few products to show what the margins make: one for each kind of margin of its own, the others of various
	categories, among those the reseller has a price for."""
	query, page, _item, category = shown_pages()
	size, price = DocType("Color Size Item"), DocType("Item Price")
	priced = (
		query.join(size)
		.on((size.parent == page.name) & (size.parenttype == PRODUCT))
		.join(price)
		.on(price.item_code == size.item_code)
		.where(price.price_list.isin(price_lists or [""]) & (price.price_list_rate > 0))
		.limit(how_many)
	)
	various = [name for _group, name in priced.select(category, Min(page.name)).groupby(category).run()]
	if len(various) < how_many:  # fewer categories than that
		various += [name for (name,) in priced.select(page.name).groupby(page.name).orderby(page.name).run()]
		various = list(dict.fromkeys(various))[:how_many]
	found = find_pages(only(products=various)) if various else []
	keys = {kind: key for key, kind in LISTS.items() if key != "removed"}
	own, seen = [], set()
	for rule in rules:
		if rule["kind"] not in seen:
			seen.add(rule["kind"])
			own += find_pages(only(**{keys[rule["kind"]]: [rule["target"]]}), limit=1)
	picked = {row.name: row for row in [*own, *found]}
	return list(picked.values())[:how_many]


def find_unknown(rules: list[dict]) -> dict | None:
	"""The first margin whose product, category or brand the shop does not have, or None. It would never apply, and the
	reseller would believe it does."""
	for rule in rules:
		if rule["kind"] == PRODUCT:
			query, page, _item, _category = shown_pages()
			known = query.select(page.name).where(page.name == rule["target"]).limit(1).run()
		else:
			known = frappe.db.exists(rule["kind"], rule["target"])
		if not known:
			return rule
	return None


def name_target(rule: dict) -> str:
	"""A margin's product, category or brand, as the row of the page names it."""
	if rule["kind"] == PRODUCT:
		product = frappe.db.get_value(PRODUCT, rule["target"], ["display_name", "item_style"], as_dict=True)
		return (product and (product.display_name or product.item_style)) or rule["target"]
	return rule["target"]


def get_lineage_reader():
	"""category -> itself and those above it, the nearest first."""
	parents = {
		row.name: row.parent_item_group
		for row in frappe.get_all("Item Group", fields=["name", "parent_item_group"])
	}

	def read_lineage(group):
		names = []
		while group and group not in names:
			names.append(group)
			group = parents.get(group)
		return names

	return read_lineage
