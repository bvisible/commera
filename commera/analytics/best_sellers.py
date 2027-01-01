# //// Neoffice — added file (no upstream equivalent)
"""What sold best over a period: one row per product, its sizes and colours together.

The figures are those of the rest of the revenue report: the same orders (is_webshop_order, drafts included), by their
date, for one shop or all of them. An amount is the net of the lines, the discounts taken off, before VAT. What
comes back is not taken off, here as in the revenue above: only a cancelled order is out."""

import frappe
from frappe.query_builder import Order
from frappe.query_builder.functions import Sum
from frappe.utils.data import cint, flt

from commera import shop
from commera.api.admin.customer_products import get_product_by_item_code
from commera.catalog.images import get_item_images
from commera.orders.queries import get_permitted_orders_query, is_webshop_order

MEASURES = ("revenue", "units")
MAX_ROWS = 100


def get_best_sellers(period, previous, website_profile=None, sort_by="revenue", limit=5) -> dict:
	"""`period` and `previous` are (first day, last day). `total` counts every product sold, not the rows sent."""
	if sort_by not in MEASURES:
		frappe.throw(frappe._("Unknown sort {0}.").format(sort_by))
	sold = get_sales_by_product(*period, website_profile)
	ranked = sorted(sold.items(), key=lambda entry: (-entry[1][sort_by], -entry[1]["units"], entry[0]))
	shown = ranked[: min(max(cint(limit), 1), MAX_ROWS)]
	before = get_sales_by_product(*previous, website_profile)
	names, pages = describe([product for product, _totals in shown])
	images = get_item_images([code for _product, totals in shown for code in totals["item_codes"]])
	return {
		"total": len(sold),
		"products": [
			{
				"product": product,
				"title": names.get(product) or product,
				"has_page": product in pages,
				"image": next((images[code] for code in totals["item_codes"] if images.get(code)), None),
				**{
					measure: {
						"value": totals[measure],
						"previous": before.get(product, {}).get(measure, 0.0),
					}
					for measure in MEASURES
				},
			}
			for product, totals in shown
		],
	}


def get_sales_by_product(start, end, website_profile) -> dict:
	"""{product: units, revenue, and its item codes, the most sold first}."""
	order = frappe.qb.DocType("Sales Order")
	line = frappe.qb.DocType("Sales Order Item")
	units = Sum(line.stock_qty)  # a box of six counts for six, as in the stock report
	query = (
		frappe.qb.from_(line)
		.join(order)
		.on(order.name == line.parent)
		.select(line.item_code, units.as_("units"), Sum(line.base_net_amount).as_("revenue"))
		.where(is_webshop_order(order))
		.where(order.name.isin(get_permitted_orders_query(["name"])))
		.where((order.transaction_date >= start) & (order.transaction_date <= end))
		.groupby(line.item_code)
		.orderby(units, order=Order.desc)
	)
	for condition in shop.get_order_filters(website_profile):
		query = query.where(condition)
	rows = query.run(as_dict=True)
	product_of = get_product_by_item_code([row.item_code for row in rows]) if rows else {}
	products: dict = {}
	for row in rows:
		totals = products.setdefault(
			product_of[row.item_code], {"units": 0.0, "revenue": 0.0, "item_codes": []}
		)
		totals["units"] += flt(row.units)
		totals["revenue"] += flt(row.revenue)
		totals["item_codes"].append(row.item_code)
	return products


def describe(products: list) -> tuple[dict, set]:
	"""The name of each product, and those the merchant can open in Commera."""
	if not products:
		return {}, set()
	named = {"name": ["in", products]}
	names = dict(frappe.get_all("Item", filters=named, fields=["name", "item_name"], as_list=True))
	filters = {"item_template": ["in", products]}
	return names, set(frappe.get_all("Style Attribute Configurator", filters=filters, pluck="item_template"))
