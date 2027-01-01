# //// Neoffice — added file (no upstream equivalent)
"""The ERPNext Pricing Rules a visitor gets, for the "On sale" filter of the list and the card mark.
A rule counts when it asks the visitor for nothing but the product and its quantity."""

import frappe
from frappe import _
from frappe.query_builder import Criterion, DocType
from frappe.utils import cint, flt, getdate, nowdate

from commera.storefront.cache import get_or_compute, get_request_memo

CACHE_DOMAINS = ("catalog", "prices", "discounts", "shop")
CACHE_SECONDS = 300
APPLY_ON = ("Item Code", "Item Group", "Brand")
PAGE = "Style Attribute Variant"
# A rule that sets one of these waits for something the visitor does not bring yet: not a promotion for all.
WAITING_FIELDS = (
	"customer",
	"customer_group",
	"territory",
	"campaign",
	"sales_partner",
	"for_price_list",
	"min_amt",
	"max_amt",
	"apply_rule_on_other",
	"mixed_conditions",
	"coupon_code_based",
	"condition",
	"warehouse",
)
# A rule that names one of these counts only when it names the shop's own.
STORE_FIELDS = ("company", "currency")
RULE_FIELDS = (
	"name",
	"apply_on",
	"min_qty",
	"rate_or_discount",
	"discount_percentage",
	"discount_amount",
	"valid_from",
	"valid_upto",
	*WAITING_FIELDS,
	*STORE_FIELDS,
)


def is_asked(filters) -> bool:
	"""Whether the "On sale" filter or a discount tranche is asked: the rules widen what they keep."""
	return bool(filters and (filters.get("has_discount") or filters.get("min_discount")))


def get_rules() -> list[dict]:
	"""One `{min_qty, percent, items, groups, brands}` per rule that counts (`min_qty` 0: one piece is enough;
	`percent` 0: it takes an amount; `groups` come with every group below them)."""
	# The marks and every discount tranche of one list ask for them: the request reads them once, cache or not.
	return get_request_memo(
		"promotion_rules",
		lambda: get_or_compute("promotion_rules", {}, CACHE_DOMAINS, read_rules, ttl=CACHE_SECONDS),
	)


def read_rules() -> list[dict]:
	rule = DocType("Pricing Rule")
	meta = frappe.get_meta("Pricing Rule")
	fields = [field for field in RULE_FIELDS if meta.has_field(field) or field == "name"]
	query = (
		frappe.qb.from_(rule)
		.select(*(rule[field] for field in fields))
		.where(
			(rule.disable == 0)
			& (rule.selling == 1)
			& (rule.price_or_product_discount == "Price")
			& rule.apply_on.isin(list(APPLY_ON))
		)
	)
	# The shop's own rules are priced by the shop's engine, not by the ERP's (discounts/records.py).
	if meta.has_field("custom_applied_by_shop"):
		query = query.where(rule.custom_applied_by_shop == 0)
	rows = query.run(as_dict=True)
	from commera.platform.store_config import (  # utils imports this module
		get_store_company,
		get_store_currency,
	)

	today = getdate(nowdate())
	store = {"company": get_store_company(), "currency": get_store_currency()}
	counted = [row for row in rows if gives_a_discount_to_all(row, today, store)]
	if not counted:
		return []

	names = [row["name"] for row in counted]
	items = read_children("Pricing Rule Item Code", "item_code", names)
	groups = read_children("Pricing Rule Item Group", "item_group", names)
	brands = read_children("Pricing Rule Brand", "brand", names)
	rules = []
	for row in counted:
		of_items = items.get(row["name"], []) if row["apply_on"] == "Item Code" else []
		of_groups = groups.get(row["name"], []) if row["apply_on"] == "Item Group" else []
		of_brands = brands.get(row["name"], []) if row["apply_on"] == "Brand" else []
		if of_items or of_groups or of_brands:
			rules.append(
				{
					"min_qty": get_min_qty(row),
					"percent": get_percent(row),
					"items": of_items,
					"groups": of_groups,
					"brands": of_brands,
				}
			)
	return expand_groups(rules)


def gives_a_discount_to_all(row: dict, today, store: dict) -> bool:
	if row.get("valid_from") and getdate(row["valid_from"]) > today:
		return False
	if row.get("valid_upto") and getdate(row["valid_upto"]) < today:
		return False
	if any(row.get(field) for field in WAITING_FIELDS):
		return False
	if any(row.get(field) and row[field] != store[field] for field in STORE_FIELDS):
		return False
	if row["rate_or_discount"] == "Discount Percentage":
		return flt(row["discount_percentage"]) > 0
	if row["rate_or_discount"] == "Discount Amount":
		return flt(row["discount_amount"]) > 0
	return False


def get_min_qty(row: dict) -> int:
	"""The pieces to buy: a rule for one piece is the same as a rule with no quantity."""
	return cint(row["min_qty"]) if cint(row["min_qty"]) > 1 else 0


def get_percent(row: dict) -> float:
	"""The share a rule takes off the price; an amount is no share (it depends on the price it comes off)."""
	return flt(row["discount_percentage"]) if row["rate_or_discount"] == "Discount Percentage" else 0.0


def read_children(doctype: str, field: str, names: list[str]) -> dict[str, list[str]]:
	child = DocType(doctype)
	rows = (
		frappe.qb.from_(child)
		.select(child.parent, child[field])
		.where(child.parent.isin(names) & (child.parenttype == "Pricing Rule"))
		.run()
	)
	by_rule: dict[str, list[str]] = {}
	for parent, value in rows:
		by_rule.setdefault(parent, []).append(value)
	return by_rule


def expand_groups(rules: list[dict]) -> list[dict]:
	"""Each rule on an Item Group also covers the groups below it."""
	named = sorted({group for rule in rules for group in rule["groups"]})
	if not named:
		return rules
	group, parent = DocType("Item Group"), DocType("Item Group").as_("parent_group")
	rows = (
		frappe.qb.from_(parent)
		.inner_join(group)
		.on((group.lft >= parent.lft) & (group.rgt <= parent.rgt))
		.where(parent.name.isin(named))
		.select(parent.name, group.name)
		.run()
	)
	below: dict[str, list[str]] = {}
	for named_group, member in rows:
		below.setdefault(named_group, []).append(member)
	for rule in rules:
		members = {member for named_group in rule["groups"] for member in below.get(named_group, [])}
		rule["groups"] = sorted(members)
	return rules


def variant_is_promoted(variant, at_least: float = 0):
	"""The criterion on a page: a rule covers its Item, a size, or the group or brand of either. `at_least` keeps
	the rules taking off that share for one piece (a discount tranche), never one that waits for a quantity."""
	rules = [
		rule for rule in get_rules() if not at_least or (rule["percent"] >= at_least and not rule["min_qty"])
	]
	items = sorted({code for rule in rules for code in rule["items"]})
	groups = sorted({group for rule in rules for group in rule["groups"]})
	brands = sorted({brand for rule in rules for brand in rule["brands"]})
	if not (items or groups or brands):
		return variant.name.isin([""])

	item, size = DocType("Item"), DocType("Color Size Item")

	def with_a_size_in(item_codes):
		sized = frappe.qb.from_(size).select(size.parent)
		return variant.name.isin(sized.where((size.parenttype == PAGE) & size.item_code.isin(item_codes)))

	criteria = []
	if items:
		criteria += [variant.item_style.isin(items), with_a_size_in(items)]
	if groups:
		in_groups = frappe.qb.from_(item).select(item.name).where(item.item_group.isin(groups))
		criteria += [variant.item_style.isin(in_groups), with_a_size_in(in_groups)]
	if brands:
		of_brands = frappe.qb.from_(item).select(item.name).where(item.brand.isin(brands))
		criteria += [variant.item_style.isin(of_brands), with_a_size_in(of_brands)]
	return Criterion.any(criteria)


def get_marks(page_names: list[str]) -> dict[str, dict]:
	"""`{page: its mark}` for the pages a rule covers. Two queries and the cached rules, whatever the number of pages."""
	return make_marks(get_coverage(list(page_names))) if page_names and get_rules() else {}


def get_size_marks(item_codes: list[str]) -> dict[str, dict]:
	"""The same for each size alone, for the page where one is chosen."""
	if not item_codes or not get_rules():
		return {}
	fields = ["name", "variant_of", "item_group", "brand"]
	sizes = frappe.get_all("Item", filters={"name": ("in", item_codes)}, fields=fields)
	return make_marks(
		{size.name: ({size.name, size.variant_of}, {size.item_group}, {size.brand}) for size in sizes}
	)


def make_marks(coverage: dict[str, tuple[set, set, set]]) -> dict[str, dict]:
	"""`min_qty` is the fewest pieces that give a discount (0 for one piece), `text` what a card and a page say of it."""
	rules = [
		(rule["min_qty"], set(rule["items"]), set(rule["groups"]), set(rule["brands"]))
		for rule in get_rules()
	]
	marks = {}
	for page, (codes, groups, brands) in coverage.items():
		quantities = [
			qty
			for qty, items, named, named_brands in rules
			if codes & items or groups & named or brands & named_brands
		]
		if quantities:
			few = min(quantities)
			text = _("On sale from {0} pieces").format(few) if few else _("On sale")
			marks[page] = {"min_qty": few, "text": text}
	return marks


def get_coverage(page_names: list[str]) -> dict[str, tuple[set[str], set[str], set[str]]]:
	"""`{page: (its Item codes, their Item Groups, their Brands)}`: the template Item and every size Item of
	each page."""
	variant, size, item = DocType(PAGE), DocType("Color Size Item"), DocType("Item")
	templates = frappe.qb.from_(variant).select(variant.name, variant.item_style)
	sizes = frappe.qb.from_(size).select(size.parent, size.item_code)
	codes: dict[str, set[str]] = {name: set() for name in page_names}
	for name, item_style in templates.where(variant.name.isin(page_names)).run():
		codes[name].add(item_style)
	for parent, item_code in sizes.where((size.parenttype == PAGE) & size.parent.isin(page_names)).run():
		codes[parent].add(item_code)
	for page_codes in codes.values():
		page_codes.discard(None)

	every_code = sorted({code for page_codes in codes.values() for code in page_codes})
	group_of, brand_of = {}, {}
	if every_code:
		for code, item_group, brand in (
			frappe.qb.from_(item)
			.select(item.name, item.item_group, item.brand)
			.where(item.name.isin(every_code))
			.run()
		):
			group_of[code], brand_of[code] = item_group, brand
	return {
		name: (
			page_codes,
			{group_of[code] for code in page_codes if group_of.get(code)},
			{brand_of[code] for code in page_codes if brand_of.get(code)},
		)
		for name, page_codes in codes.items()
	}
