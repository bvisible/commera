# //// Neoffice — added file (no upstream equivalent)
"""The shop list's discount tranches: "10 % off or more", "20 %"… A page counts in a tranche when the price cut
its card shows, or a Pricing Rule that takes off a share for one piece, reaches it (see promotion.py)."""

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.utils import cint, flt

from commera import guest_gates, shop
from commera.storefront.cache import get_epoch_cached, get_or_compute
from commera.webshop_catalog.facet_cache import cached_facet
from commera.webshop_catalog.shown_prices import get_cache_part

KEY = "min_discount"
# The shares a shopper can ask for; any other number written in an address is no tranche.
TRANCHES = (10, 20, 30, 50)
CACHE_DOMAINS = ("catalog", "prices", "stock", "discounts", "shop")
CACHE_SECONDS = 300
PRICE_BOUNDS = ("min_price", "max_price")


def asked_percent(filters) -> int:
	"""The tranche the list is narrowed to, 0 when it is not."""
	value = cint((filters or {}).get(KEY))
	return value if value in TRANCHES else 0


def narrow(query, card, filters):
	"""The pages of the tranche asked: the price cut their card shows, or a Pricing Rule that takes off as much for one
	piece."""
	from commera.catalog.card_prices import card_discount_percent
	from commera.webshop_catalog import promotion

	if not (tranche := asked_percent(filters)):
		return query
	promoted = promotion.variant_is_promoted(DocType("Style Attribute Variant"), at_least=tranche)
	return query.where((card_discount_percent(card) >= tranche) | promoted)


def get_label(percent) -> str:
	return _("{0}% off or more").format(percent)


def get_widest_percent(values) -> int:
	"""Of the tranches written in an address (`?min_discount=20,30`), the highest: "30 % or more" keeps every page
	of "20 % or more" that reaches 30, and the shopper who ticks the second after the first means to narrow."""
	asked = {str(value) for value in values or []}
	return max((percent for percent in TRANCHES if str(percent) in asked), default=0)


def get_asked_values(values) -> list[str]:
	"""The tranche the boxes show ticked: the highest one asked, alone, as the boxes' value."""
	widest = get_widest_percent(values)
	return [str(widest)] if widest else []


def read_card_prices(sale_price_list: str | None, compare_at_price_list: str | None) -> dict:
	"""`{"min", "max", "cuts"}` of what this shop sells: the range of its card prices and the pages whose price is cut
	by a tranche at least, `{page: percent}`, in one read kept until a price or the catalogue changes."""
	from commera.search.neo_facets import read_price_range_and_cuts

	def compute():
		rows = read_price_range_and_cuts(sale_price_list, compare_at_price_list, TRANCHES[0])
		return {
			"min": min((flt(row.lowest) for row in rows if row.lowest is not None), default=0.0),
			"max": max((flt(row.highest) for row in rows if row.highest is not None), default=0.0),
			"cuts": {row.page: flt(row.percent) for row in rows if row.page},
		}

	return get_epoch_cached(
		"card_price_summary",
		(
			sale_price_list or "",
			compare_at_price_list or "",
			shop.get_cache_suffix(),
			get_cache_part(),
		),
		("catalog", "prices"),
		compute,
		ttl=CACHE_SECONDS,
	)


def read_promoted_pages() -> dict[str, int]:
	"""`{page: the highest tranche a Pricing Rule takes it to}` for the published pages, kept as the rules are."""
	from commera.webshop_catalog import promotion

	def compute():
		shares = [rule["percent"] for rule in promotion.get_rules() if not rule["min_qty"]]
		page = DocType("Style Attribute Variant")
		reached, names, covering = {}, [], None
		for percent in TRANCHES:
			above = sorted(share for share in shares if share >= percent)
			if not above:
				break
			if above != covering:  # else the same rules as for the tranche below, so the same pages
				names = (
					frappe.qb.from_(page)
					.select(page.name)
					.where((page.is_published == 1) & promotion.variant_is_promoted(page, at_least=percent))
				).run(pluck=True)
				covering = above
			reached.update(dict.fromkeys(names, percent))
		return reached

	return get_or_compute("promoted_pages", {}, promotion.CACHE_DOMAINS, compute, ttl=CACHE_SECONDS)


def get_counts(filters: dict) -> dict[int, int]:
	"""{tranche: the visible products that reach it}, under every filter but the tranche: a page that reaches a tranche
	reaches every lower one. Only the pages with a price cut, or under a rule, are asked for."""
	from commera.catalog.grid import (
		filtered_products_query,
		get_product_base_query,
		has_price_filter,
		searches_a_secondary_market,
	)
	from commera.localization.market_prices import MarketPrices

	prices = MarketPrices.current()
	shares = dict(read_promoted_pages())
	for page_name, percent in read_card_prices(prices.sale_price_list, prices.compare_at_price_list)[
		"cuts"
	].items():
		shares[page_name] = max(percent, shares.get(page_name, 0))
	if not shares:
		return {}
	# Each of these pages is on sale already: "On sale" ticked takes none of them away, and would read every price.
	narrowed = {key: value for key, value in filters.items() if key not in (KEY, "has_discount")}
	unpriced = {key: value for key, value in narrowed.items() if key not in PRICE_BOUNDS}
	page = DocType("Style Attribute Variant")
	visible = (
		filtered_products_query(unpriced, join_sizes=False, join_item=False)
		.select(page.name)
		.where(page.name.isin(list(shares)))
	).run(pluck=True)
	if visible and (has_price_filter(narrowed) or searches_a_secondary_market(narrowed, prices)):
		# The bounds are checked on these pages alone, not on the whole shop.
		visible = (
			get_product_base_query(narrowed, visible, join_sizes=False, join_item=False).select(page.name)
		).run(pluck=True)
	counts = {percent: sum(shares[name] >= percent for name in visible) for percent in TRANCHES}
	return {percent: count for percent, count in counts.items() if count}


def shape(counts: dict[int, int]) -> list[dict]:
	return [
		{"value": str(percent), "label": get_label(percent), "count": count}
		for percent, count in sorted(counts.items())
	]


def get_facets(filters: dict) -> dict:
	"""`{"min_discount": [{value, label, count}]}` for the shop list, `{}` when the list is a text search, the visitor
	sees no price, or no tranche has a product."""
	if filters.get("search") or guest_gates.hides_prices():
		return {}
	narrowed = {key: value for key, value in filters.items() if key != KEY}
	tranches = cached_facet(
		"discount_facet", narrowed, CACHE_DOMAINS, lambda: shape(get_counts(narrowed)), ttl=CACHE_SECONDS
	)
	return {KEY: tranches} if tranches else {}
