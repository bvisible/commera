# //// Neoffice — added file (no upstream equivalent)
"""A shopper reads the price their cart will charge: what a Pricing Rule of the ERP takes off one piece is taken off here
too. ERPNext's own engine says which rule wins and what it gives, asked once for the items that are alike."""

import hashlib
from bisect import bisect_left, bisect_right
from contextlib import contextmanager
from dataclasses import replace
from itertools import combinations
from typing import NamedTuple

import frappe
from frappe.query_builder import Case, Criterion, DocType
from frappe.query_builder.functions import Coalesce, IfNull, Round
from frappe.utils import cint, flt, nowdate
from frappe.utils.nestedset import get_ancestors_of
from pypika.analytics import Min as WindowMin
from pypika.functions import Function
from pypika.terms import Field

from commera.storefront.cache import get_epoch_cached, get_request_memo
from commera.webshop_catalog.promotion import APPLY_ON, CACHE_DOMAINS, CACHE_SECONDS

# The cart starts from the lists (MarketPrices.get_base_rates) and ERPNext takes its rule off there: a price read here is
# never written on a document, or the rule would come off twice.
PAGE = "Style Attribute Variant"
RULE_FIELDS = (
	"name",
	"apply_on",
	"price_or_product_discount",
	"rate_or_discount",
	"rate",
	"discount_amount",
	"discount_percentage",
	*("min_qty", "max_qty", "min_amt", "max_amt"),
	"condition",
	"is_cumulative",
	"customer",
	"customer_group",
	"territory",
	"other_item_code",
	"other_item_group",
	"other_brand",
)
# The tree each of these fields names a branch of, and the field of the Customer that sits in it.
CUSTOMER_TREES = {"customer_group": "Customer Group", "territory": "Territory"}
# {what an item has: what a rule names}. ERPNext reads the unit of sale of a rule for the first and the third alone.
COLUMNS = {"name": "item_code", "variant_of": "item_code", "item_group": "item_group", "brand": "brand"}


class Effect(NamedTuple):
	"""What ERPNext writes on the line of one piece. `several` rules added up: it holds at this very price only."""

	rate: float = 0.0
	margin_type: str | None = None
	margin: float = 0.0
	percent: float = 0.0
	amount: float = 0.0
	precision: int = 2
	several: bool = False
	by_steps: bool = False

	def apply(self, price, round_off=flt):
		"""ERPNext's own reckoning of a line (taxes_and_totals), before its last rounding: 15 rounds nothing on the way, 16 the
		price with its margin, then the discount. `price` may be a column, with SQL's `round_off`."""
		rate = self.rate or round_off(price, self.precision)
		if self.margin:
			rate = rate + (rate * self.margin / 100 if self.margin_type == "Percentage" else self.margin)
			rate = round_off(rate, self.precision) if self.by_steps else rate
		if not self.percent:
			return rate - self.amount
		if self.by_steps:
			return rate - round_off(rate * self.percent / 100, self.precision)
		return rate * (1.0 - self.percent / 100.0)

	def leave(self, price: float) -> float:
		return flt(max(self.apply(price), 0), self.precision)

	@property
	def changes_a_price(self) -> bool:
		return bool(self.rate or self.margin or self.percent or self.amount)


def take_off(prices, sale: dict, compare_at: dict) -> tuple[dict, dict]:
	"""(sale, compare-at) rates by item as the shopper reads them: the price left by the ERP's rule, and the highest price
	before it, struck through. `sale` and `compare_at` are those of the lists."""
	if not read_rules(prices):
		return sale, compare_at
	before = {code: prices.price(sale.get(code), compare_at.get(code)) for code in {*sale, *compare_at}}
	left = {code: effect.leave(before[code]) for code, effect in find_effects(prices, before).items()}
	if not left:
		return sale, compare_at
	struck = {code: max(before[code], flt(compare_at.get(code))) for code in left}
	return {**sale, **left}, {**compare_at, **struck}


# ---------------------------------------------------------------------------------------------
# The rules that can reach a line of this shopper's cart


def are_changed() -> bool:
	"""Whether a rule may change a price this request shows: a search index and SQL's own rounding do not know it."""
	from commera.localization.market_prices import MarketPrices

	return bool(read_rules(MarketPrices.current()))


def get_named_buyer(prices) -> str | None:
	"""The customer of `prices` when they read other prices than a visitor, for a rule that names them, their group or their
	territory, or whose condition reads their cart: their pages are then theirs alone."""
	if not prices.customer:
		return None
	rules, public = read_rules(prices), read_rules(replace(prices, customer=None))
	if any(rule["customer"] or rule["condition"] for rule in rules):
		return prices.customer
	same = {rule["name"] for rule in rules} == {rule["name"] for rule in public}
	return None if same else prices.customer


def get_cache_part(prices=None) -> str:
	"""What the rules add to the key of a cache that holds prices: which ones this reader is under, the market a condition can
	read, and the reader when one names them. Empty with no rule. By default, for this request."""
	from commera.localization.market_prices import MarketPrices

	prices = prices or MarketPrices.current()
	if not (rules := read_rules(prices)):
		return ""
	names = "|".join(sorted(rule["name"] for rule in rules))
	digest = hashlib.sha256(names.encode()).hexdigest()[:12]
	return f"|{digest}|{prices.handle}|{get_named_buyer(prices) or ''}"


def read_rules(prices) -> list[dict]:
	"""The rules in force for the list, the currency and the buyer of `prices`, each with the items, groups and brands it is
	set on. None when no rule changes a price: the shop then reads its lists alone."""
	from commera.neo_core import get_buyer_ranks

	key = (nowdate(), prices.sale_price_list, prices.currency, prices.customer)

	def read():
		buyer = get_buyer_ranks(prices.customer)
		return get_epoch_cached(
			"shown_price_rules",
			(*key, *buyer.values()),
			CACHE_DOMAINS,
			lambda: load_rules(prices, buyer),
			ttl=CACHE_SECONDS,
		)

	# One page asks for them at each of its prices.
	return get_request_memo(f"shown_price_rules:{key}", read)


def load_rules(prices, buyer: dict) -> list[dict]:
	from commera.discounts.records import NEVER
	from commera.platform.store_config import get_store_company

	rule = DocType("Pricing Rule")
	today = nowdate()

	def is_ours(field, value):
		return IfNull(rule[field], "").isin(["", value or ""])

	rows = (
		frappe.qb.from_(rule)
		.select(*(rule[field] for field in RULE_FIELDS))
		.where(
			(rule.disable == 0)
			& (rule.selling == 1)
			& rule.apply_on.isin(list(APPLY_ON))
			& (IfNull(rule.coupon_code_based, 0) == 0)
			# The shop applies its own discounts itself (discounts/records.py).
			& (IfNull(rule.condition, "") != NEVER)
			& (IfNull(rule.campaign, "") == "")
			& (IfNull(rule.sales_partner, "") == "")
			& is_ours("company", get_store_company())
			& is_ours("for_price_list", prices.sale_price_list)
			& is_ours("customer", prices.customer)
			& (IfNull(rule.valid_from, "2000-01-01") <= today)
			& (IfNull(rule.valid_upto, "2500-12-31") >= today)
		)
		.run(as_dict=True)
	)
	trees = {field: get_branch(tree, buyer.get(field)) for field, tree in CUSTOMER_TREES.items()}
	rules = [row for row in rows if all(not row[field] or row[field] in trees[field] for field in trees)]
	if not any(rule["price_or_product_discount"] == "Price" for rule in rules):
		return []
	return add_coverage(rules)


def get_branch(tree: str, name: str | None) -> set[str]:
	return {name, *get_ancestors_of(tree, name)} if name else set()


def add_coverage(rules: list[dict]) -> list[dict]:
	"""`on`: {"item_code" | "item_group" | "brand": {a name the rule is set on: its units of sale, "" for any}}, the groups with
	all below them. `given_to`: the same names for the other article a rule is for, with whether it is the very one named."""
	by_name = {rule["name"]: rule for rule in rules}
	fields = {frappe.scrub(kind): kind for kind in APPLY_ON}
	for rule in rules:
		rule["on"] = {field: {} for field in fields}
		rule["given_to"] = {
			field: {other: True} if (other := rule.pop(f"other_{field}", None)) else {} for field in fields
		}
	for field, kind in fields.items():
		child = DocType(f"Pricing Rule {kind}")
		rows = (
			frappe.qb.from_(child)
			.select(child.parent, child[field], child.uom)
			.where(child.parent.isin(list(by_name)) & (child.parenttype == "Pricing Rule"))
			.run()
		)
		for parent, value, uom in rows:
			if by_name[parent]["apply_on"] == kind and value:
				by_name[parent]["on"][field].setdefault(value, []).append(uom or "")
	below = get_groups_below(
		{group for rule in rules for part in ("on", "given_to") for group in rule[part]["item_group"]}
	)
	for rule in rules:
		by_the_unit = any(any(units) for names in rule["on"].values() for units in names.values())
		rule["counts_otherwise"] = bool(
			by_the_unit or cint(rule["is_cumulative"]) or any(rule["given_to"].values())
		)
		groups: dict[str, list] = {}
		for group, units in rule["on"]["item_group"].items():
			for member in below.get(group, {group}):
				groups.setdefault(member, []).extend(units)
		rule["on"]["item_group"] = groups
		others = rule["given_to"]["item_group"]
		others.update({member: member == group for group in list(others) for member in below.get(group, ())})
	return rules


def get_groups_below(groups: set[str]) -> dict[str, set[str]]:
	if not groups:
		return {}
	group, above = DocType("Item Group"), DocType("Item Group").as_("above")
	rows = (
		frappe.qb.from_(above)
		.inner_join(group)
		.on((group.lft >= above.lft) & (group.rgt <= above.rgt))
		.where(above.name.isin(list(groups)))
		.select(above.name, group.name)
		.run()
	)
	below: dict[str, set[str]] = {}
	for name, member in rows:
		below.setdefault(name, set()).add(member)
	return below


# ---------------------------------------------------------------------------------------------
# What they do to each item


def find_effects(prices, before: dict[str, float]) -> dict[str, Effect]:
	"""The items a rule changes the price of, and how, from the price each has `before` it. The items ERPNext finds the same way
	under the same rules, sold in the same unit, at prices no rule tells apart, get one answer of it."""
	rules, buyer = read_rules(prices), get_named_buyer(prices)
	seller = (nowdate(), prices.sale_price_list, prices.currency, prices.wholesale, prices.handle, buyer)
	effects, answers = {}, {}

	def ask(line, *alike) -> Effect:
		if alike not in answers:
			answers[alike] = Effect(
				*get_epoch_cached(
					"shown_price_effect",
					(*seller, *alike),
					CACHE_DOMAINS,
					lambda: tuple(ask_the_erp(prices, line)),
					ttl=CACHE_SECONDS,
				)
			)
		return answers[alike]

	for item in read_items([code for code, price in before.items() if price is not None], rules):
		line = get_line(item, before[item["name"]])
		found = [(rule, ways) for rule in rules if (ways := get_ways(rule, line))]
		reached = [rule for rule, _ways in found]
		if not any(rule["price_or_product_discount"] == "Price" for rule in reached):
			continue
		same_rules = tuple((rule["name"], ways, get_counted_with(rule, line)) for rule, ways in found)
		alike = (same_rules, line["uom"], line["factor"])
		effect = ask(line, *alike, get_place(reached, line, known=bool(buyer)))
		if effect.several:
			effect = ask(line, *alike, (line["price"],))
		if effect.changes_a_price:
			effects[item["name"]] = effect
	return effects


def read_items(codes: list[str], rules: list[dict]) -> list[dict]:
	"""The items a rule may reach, of `codes`."""
	from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE

	if not codes or not rules:
		return []
	item, rows = DocType("Item"), []
	for chunk in frappe.utils.create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		query = get_reached_query(rules, item)
		rows += query.where(item.name.isin(chunk)).run(as_dict=True)
	return rows


def get_reached_query(rules: list[dict], item):
	unit, criteria = DocType("UOM Conversion Detail"), []
	for column, field in COLUMNS.items():
		if named := {name for rule in rules for name in (*rule["on"][field], *rule["given_to"][field])}:
			criteria.append(item[column].isin(sorted(named)))
	return (
		frappe.qb.from_(item)
		.left_join(unit)
		.on((unit.parent == item.name) & (unit.parenttype == "Item") & (unit.uom == item.sales_uom))
		.select(item.name, item.variant_of, item.item_group, item.brand, item.stock_uom, item.sales_uom)
		.select(unit.conversion_factor)
		.where(Criterion.any(criteria) if criteria else item.name.isin([""]))
	)


def get_line(item: dict, price: float) -> dict:
	line = {**item, "price": price, "uom": item["sales_uom"] or item["stock_uom"], "factor": 1.0}
	if line["uom"] != item["stock_uom"] and not (factor := flt(item["conversion_factor"])):
		from erpnext.stock.get_item_details import get_conversion_factor

		factor = flt(get_conversion_factor(item["name"], line["uom"]).get("conversion_factor"))
	if line["uom"] != item["stock_uom"]:
		line["factor"] = factor or 1.0
	return line


def get_ways(rule: dict, line: dict) -> tuple:
	"""How ERPNext finds the item for this rule (pricing_rule.utils._get_pricing_rules), and whether the discount is for it. Empty
	when it does not find it."""
	ways = []
	for column, field in COLUMNS.items():
		units = rule["on"][field].get(line[column], ())
		if column in ("name", "item_group"):
			units = [unit for unit in units if unit in ("", line["uom"])]
		ways += [(column, unit) for unit in units]
		if line[column] in rule["given_to"][field]:
			ways.append((column, rule["given_to"][field][line[column]]))
	return tuple(ways)


def has_amount(rule: dict) -> bool:
	return bool(flt(rule["min_amt"]) or flt(rule["max_amt"]))


def get_counted_with(rule: dict, line: dict) -> str | None:
	"""What was sold before counts for the article, the group or the brand of the line, each with its own sum."""
	bounded = has_amount(rule) or flt(rule["min_qty"]) or flt(rule["max_qty"])
	if not (cint(rule["is_cumulative"]) and bounded):
		return None
	field = frappe.scrub(rule["apply_on"])
	return line["name"] if field == "item_code" else line[field]


def get_place(rules: list[dict], line: dict, known: bool) -> tuple:
	"""Where the price of the line stands for these rules: two prices at the same place get the same answer of the ERP."""
	price = line["price"]
	if any(word in (rule["condition"] or "") for rule in rules for word in ("items", "total")):
		return line["name"], price
	offers = [rule for rule in rules if rule["price_or_product_discount"] == "Price"]
	# An amount or a price in another unit, or with what was sold before; an article given for one piece, whose worth is not the
	# price of this line; for a known buyer, three offers and more, of which two can add up against their own.
	otherwise = [rule for rule in rules if rule["counts_otherwise"]]
	if any(
		has_amount(rule) or (len(offers) > 1 and rule["rate_or_discount"] == "Rate") for rule in otherwise
	):
		return (price,)
	if (known and len(offers) > 2) or any(gives_for_one_piece(rule, line) for rule in rules):
		return (price,)
	points = get_turning_points(rules, offers, line["factor"])
	return bisect_left(points, price), bisect_right(points, price)


def gives_for_one_piece(rule: dict, line: dict) -> bool:
	is_a_gift = rule["price_or_product_discount"] == "Product"
	return is_a_gift and (cint(rule["is_cumulative"]) or flt(rule["min_qty"]) <= line["factor"])


def get_turning_points(rules: list[dict], offers: list[dict], factor: float) -> list[float]:
	"""The prices on each side of which the ERP may choose another rule: the amounts a rule asks for, and the price at which two offers
	are worth the same, whoever they are for: the better one wins (hook `choose_pricing_rules`)."""
	points = {flt(rule[field]) for rule in rules for field in ("min_amt", "max_amt")}
	for one, other in combinations([get_offer(rule, factor) for rule in offers], 2):
		if one[0] != other[0]:
			points.add((other[1] - one[1]) / (one[0] - other[0]))
	return sorted({round(point, 6) for point in points if point > 0})


def get_offer(rule: dict, factor: float) -> tuple[float, float]:
	if rule["rate_or_discount"] == "Rate":
		return 0.0, flt(rule["rate"]) * factor
	if rule["rate_or_discount"] == "Discount Amount":
		return 1.0, -flt(rule["discount_amount"])
	return 1 - flt(rule["discount_percentage"]) / 100, 0.0


# ---------------------------------------------------------------------------------------------
# The question put to ERPNext


def ask_the_erp(prices, line: dict) -> Effect:
	"""What ERPNext does to one piece of the item, alone in a cart of this buyer."""
	from erpnext.accounts.doctype.pricing_rule.pricing_rule import get_pricing_rule_for_item
	from erpnext.controllers.taxes_and_totals import calculate_taxes_and_totals

	cart, row = make_cart(prices, line)
	args = frappe._dict(
		{
			**{field: cart.get(field) for field in cart.meta.get_valid_columns()},
			**row.as_dict(),
			"doctype": cart.doctype,
			"customer": prices.customer,
			"price_list": prices.sale_price_list,
			"transaction_type": "selling",
			"variant_of": line["variant_of"],
			"ignore_pricing_rule": 0,
		}
	)
	try:
		with without_messages():
			answer = get_pricing_rule_for_item(args, doc=cart) or {}
	except Exception:
		# The cart says why it refuses; a page that only shows a price stays open, at the price of the list.
		frappe.log_error("Shown prices: ERPNext refused a pricing rule", frappe.get_traceback())
		return Effect()
	kept, written = is_kept_for_another(row, answer), is_written(cart, row, answer)
	# A margin is read again on every rule the line was found under, even one for another article (calculate_margin).
	return Effect(
		rate=flt(answer.get("price_list_rate")) if written else 0.0,
		margin_type=answer.get("margin_type"),
		margin=flt(answer.get("margin_rate_or_amount")),
		percent=0.0 if kept else flt(answer.get("discount_percentage"), row.precision("discount_percentage")),
		amount=0.0
		if kept or not written
		else flt(answer.get("discount_amount"), row.precision("discount_amount")),
		precision=row.precision("rate"),
		several=len(frappe.parse_json(answer.get("pricing_rules") or "[]")) > 1,
		by_steps=hasattr(calculate_taxes_and_totals, "calculate_item_rate"),
	)


def make_cart(prices, line: dict):
	from commera.checkout.prices import MARKET_FIELD
	from commera.neo_core import get_buyer_ranks
	from commera.orders.web_cart import count_the_lists
	from commera.platform.store_config import get_store_company

	cart = frappe.new_doc("Quotation")
	cart.update(
		{
			"quotation_to": "Customer",
			"party_name": prices.customer,
			"company": get_store_company(),
			"order_type": "Shopping Cart",
			"transaction_date": nowdate(),
			"selling_price_list": prices.sale_price_list,
			"currency": prices.currency,
			"conversion_rate": get_rate_to_the_company(prices.currency),
			"commera_is_wholesale": int(prices.wholesale),
			MARKET_FIELD: prices.handle,
			**get_buyer_ranks(prices.customer),
		}
	)
	row = cart.append(
		"items",
		{
			"item_code": line["name"],
			"item_group": line["item_group"],
			"brand": line["brand"],
			"qty": 1,
			"uom": line["uom"],
			"stock_uom": line["stock_uom"],
			"conversion_factor": line["factor"],
			"stock_qty": line["factor"],
			"price_list_rate": line["price"],
			"rate": line["price"],
			"amount": line["price"],
			"warehouse": frappe.get_cached_doc("Commera Settings").ecommerce_warehouse,
		},
	)
	cart.update(count_the_lists(cart))
	return cart, row


def get_rate_to_the_company(currency: str) -> float:
	"""As the cart has it: a condition may read a total in the currency of the company."""
	import erpnext
	from erpnext.setup.utils import get_exchange_rate

	from commera.platform.store_config import get_store_company

	def read():
		return flt(
			get_exchange_rate(
				currency, erpnext.get_company_currency(get_store_company()), nowdate(), "for_selling"
			)
		)

	return get_request_memo(f"rate_to_the_company:{currency}", read)


@contextmanager
def without_messages():
	"""« Buy two and the offer applies »: ERPNext says it to whoever writes a document, not to who opens a page."""
	muted = frappe.flags.mute_messages
	frappe.flags.mute_messages = True
	try:
		yield
	finally:
		frappe.flags.mute_messages = muted


def is_written(cart, row, answer: dict) -> bool:
	"""Whether ERPNext writes the price and the amount of its answer on the line (doc_events/web_cart.py): not on an article that
	only gives a discount on another one."""
	if answer.get("validate_applied_rule") or answer.get("price_or_product_discount") != "Price":
		return False
	row.discount_percentage = None
	cart.apply_pricing_rule_on_items(row, answer)
	return row.discount_percentage is not None


def is_kept_for_another(row, answer: dict) -> bool:
	"""A discount on another article is found from the article that gives it too, and is not taken off that one
	(set_missing_item_details). The page knows the article by the names the cart does: its own, its model's, its group, its brand."""
	from commera.orders.web_cart import get_names

	named = frappe.parse_json(answer.get("apply_rule_on_other_items") or "[]")
	return bool(named) and not get_names(row, answer).intersection(named)


# ---------------------------------------------------------------------------------------------
# The same prices in SQL, for the lists sorted or bounded by price


class Greatest(Function):
	def __init__(self, *args):
		super().__init__("GREATEST", *args)


def is_price_of(price, size, personal: bool):
	"""Joins a size to its price in the lists (card_prices.py). One on request stays in the product and has no price, but in the
	list agreed with a buyer (`personal`)."""
	from commera.catalog.base_prices import (  # its imports lead to this module
		get_on_request_query,
		has_items_on_request,
	)

	joined = price.item_code == size.item_code
	if not personal and has_items_on_request():
		joined &= size.item_code.notin(get_on_request_query())
	return joined


def take_off_in_sql(sizes, sale_price_list, compare_at_price_list, personal: bool):
	"""card_prices.size_prices_query with the prices take_off gives. Its rows as they are when no rule changes one."""
	from commera.localization.market_prices import MarketPrices

	prices = replace(
		MarketPrices.current(),
		sale_price_list=sale_price_list,
		compare_at_price_list=compare_at_price_list,
		personal=personal,
	)
	effects = read_effects_of_the_shop(prices)
	if not effects:
		return sizes
	size = DocType("Color Size Item").as_("priced_size")
	listed = sizes.select(size.item_code).as_("listed_size")
	left = Case()
	for effect, codes in effects:
		price = Round(Greatest(effect.apply(listed.size_price, Round), 0), effect.precision)
		left = left.when(listed.item_code.isin(codes), effect.rate or price)
	columns = (listed.parent, listed.sale, listed.compare_at, listed.size_price)
	size = frappe.qb.from_(listed).select(*columns, left.as_("left_price")).as_("reached_size")
	price = Coalesce(size.left_price, size.size_price)
	struck = Case().when(size.left_price.notnull(), Greatest(size.size_price, Coalesce(size.compare_at, 0)))
	return frappe.qb.from_(size).select(
		size.parent,
		Coalesce(size.left_price, size.sale).as_("sale"),
		struck.else_(size.compare_at).as_("compare_at"),
		price.as_("size_price"),
		WindowMin(price).over(size.parent).as_("lowest_price"),
	)


def read_effects_of_the_shop(prices) -> list[tuple]:
	"""[(effect, sizes of the published pages)]: its `rate` is the price itself, where it does not follow the price of the list."""
	rules = read_rules(prices)
	if not rules:
		return []
	lists = (prices.price_lists, prices.currency, prices.wholesale, prices.personal)
	key = (nowdate(), *lists, get_cache_part(prices))

	def compute():
		size, page, item = DocType("Color Size Item"), DocType(PAGE), DocType("Item")
		codes = (
			get_reached_query(rules, item)
			.inner_join(size)
			.on((size.item_code == item.name) & (size.parenttype == PAGE))
			.inner_join(page)
			.on((page.name == size.parent) & (page.is_published == 1))
			.distinct()
			.run(pluck=True)
		)
		sale, compare_at = prices.get_base_rates(codes)
		before = {code: prices.price(sale.get(code), compare_at.get(code)) for code in {*sale, *compare_at}}
		sizes: dict[tuple, list[str]] = {}
		for code, effect in find_effects(prices, before).items():
			if effect.rate or effect.several:
				left, precision = effect.leave(before[code]), effect.precision
				effect = Effect(rate=left, percent=0.0 if left else 100.0, precision=precision)
			sizes.setdefault(tuple(effect), []).append(code)
		return list(sizes.items())

	found = get_epoch_cached("shown_price_effects", key, CACHE_DOMAINS, compute, ttl=CACHE_SECONDS)
	return [(Effect(*values), codes) for values, codes in found]
