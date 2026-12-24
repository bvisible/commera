# //// Neoffice — added file (no upstream equivalent)
"""The price range and the discount tranches of a list, read in one query."""

import frappe
from frappe.query_builder import Case, DocType
from frappe.query_builder.functions import Max, Min
from pypika.terms import Field

from commera import shop
from commera.card_prices import card_discount_percent, card_prices_query
from commera.webshop_catalog import sold_units


# The read of get_price_range, apart: the discount tranches are found in it too (discount_facet.py).
def published_card_prices_query(sale_price_list: str | None, compare_at_price_list: str | None):
	product = DocType("Style Attribute Variant")
	published = frappe.qb.from_(product).select(product.name).where(product.is_published == 1)
	# several shops: the price range is that of what this shop sells.
	if (condition := shop.page_condition(product)) is not None:
		published = published.where(condition)
	# nor does a used unit already sold widen it.
	if (still_there := sold_units.page_is_there(product)) is not None:
		published = published.where(still_there)
	return card_prices_query(sale_price_list, compare_at_price_list, published).as_("card_prices")


def read_price_range_and_cuts(sale_price_list: str | None, compare_at_price_list: str | None, percent: float):
	"""`{page, lowest, highest, percent}`: a row for each published product whose price is cut by `percent` at least,
	and one with no page for all the others together."""
	# added function, see published_card_prices_query.
	card_prices = published_card_prices_query(sale_price_list, compare_at_price_list)
	share, price = card_discount_percent(card_prices), Field("effective_price", table=card_prices)
	cut_page = Case().when(share >= percent, Field("parent", table=card_prices))
	return (
		frappe.qb.from_(card_prices)
		.select(
			cut_page.as_("page"),
			Min(price).as_("lowest"),
			Max(price).as_("highest"),
			Max(share).as_("percent"),
		)
		.groupby(cut_page)
	).run(as_dict=True)
