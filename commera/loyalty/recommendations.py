# //// Neoffice — added file (no upstream equivalent)
"""What a product page proposes next: the merchant's picks, then what is bought with it."""

import frappe
from frappe.query_builder import Order
from frappe.query_builder.functions import Count
from frappe.utils import add_days, today

from commera import shop  # //// Neoffice — several shops (shop.py)
from commera.catalog.grid import get_product_list
from commera.webshop_catalog import sold_units

PAGE = "Style Attribute Variant"
ONLY_PICKED_FIELD = "custom_only_picked_products"
BOUGHT_SINCE_DAYS = 180
BOUGHT_AT_LEAST = 2  # one shared basket is a coincidence


def get_proposed_pages(configurator: str, limit: int) -> list[str]:
	"""Published pages of other products: the picks in their order, then the most often bought together."""
	names = get_picked_pages(configurator)
	if not shows_picks_only(configurator):
		names += get_bought_together_pages(configurator)
	return keep_offered(names, [configurator], limit)


def shows_picks_only(configurator: str) -> bool:
	"""The merchant switched « complete by itself » off: nothing but their picks shows under the product."""
	if not frappe.get_meta("Style Attribute Configurator").has_field(ONLY_PICKED_FIELD):
		return False
	return bool(frappe.db.get_value("Style Attribute Configurator", configurator, ONLY_PICKED_FIELD))


def get_suggested_pages(configurators: list[str], limit: int, looked_up: int) -> list[str]:
	"""Published pages often bought with what the cart holds, line after line, none of the cart's own products."""
	names = [name for held in configurators[:looked_up] for name in get_bought_together_pages(held)]
	return keep_offered(names, configurators, limit)


def keep_offered(names: list[str], excluded: list[str], limit: int) -> list[str]:
	"""Those of `names` that are published and sell another product than `excluded`, each once, in their order."""
	if not names:
		return []
	offered = set(
		frappe.get_all(
			PAGE,
			filters={"name": ("in", names), "is_published": 1, "configurator": ("not in", excluded)},
			pluck="name",
		)
	)
	# //// Neoffice — several shops: only what this shop sells is proposed; a used unit already sold is not.
	sold_here = shop.sold_pages([name for name in dict.fromkeys(names) if name in offered])
	return sold_units.leave_out_gone(sold_here)[:limit]


def get_cards_in_order(names: list[str]) -> list[dict]:
	position = {name: index for index, name in enumerate(names)}
	cards = get_product_list(product_list=names, page_length=len(names))
	return sorted(cards, key=lambda card: position[card["name"]])


def get_picked_pages(configurator: str) -> list[str]:
	return frappe.get_all(
		"Recommended Variant",
		filters={"parent": configurator, "parenttype": "Style Attribute Configurator"},
		order_by="idx asc",
		pluck="item_variant",
	)


def get_bought_together_pages(configurator: str) -> list[str]:
	"""Pages of other products found on the same invoices as this one's sizes, lately."""
	size, page = frappe.qb.DocType("Color Size Item"), frappe.qb.DocType(PAGE)
	own = (
		frappe.qb.from_(size)
		.join(page)
		.on(page.name == size.parent)
		.select(size.item_code)
		.where(page.configurator == configurator)
	).run(pluck=True)
	if not own:
		return []

	line, invoice = frappe.qb.DocType("Sales Invoice Item"), frappe.qb.DocType("Sales Invoice")
	baskets = (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(line.parent)
		.where(line.item_code.isin(own))
		.where((invoice.docstatus == 1) & (invoice.posting_date >= add_days(today(), -BOUGHT_SINCE_DAYS)))
	)
	shared = Count(line.parent).distinct()
	rows = (
		frappe.qb.from_(line)
		.join(size)
		.on(size.item_code == line.item_code)
		.join(page)
		.on(page.name == size.parent)
		.select(page.name)
		.where(line.parent.isin(baskets))
		.where(page.configurator != configurator)
		.groupby(page.name)
		.having(shared >= BOUGHT_AT_LEAST)
		.orderby(shared, order=Order.desc)
		.orderby(page.name)
		.limit(50)
	).run(pluck=True)
	return rows
