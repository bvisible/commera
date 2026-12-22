# //// Neoffice — added file (no upstream equivalent). The partner API, version 1: what a key reads.
"""The partner API, version 1, reading: products of the access's shop, one product, the key owner's orders, one order.
The price is the customer's own, the stock the one the merchant chose to tell; what is read follows the scopes."""

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import frappe
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count
from frappe.utils import flt

from commera import shop
from commera.commera_b2b.partner_api import catalogue, quantity
from commera.commera_b2b.partner_api.access import ApiError

PAGE_SIZE, PAGE_MAX = 50, 100
MAX_TEXT = 140


def invalid(parameter, message):
	return ApiError(422, "invalid_parameter", f"{parameter}: {message}")


# ---------------------------------------------------------------------------------------------
# What a call says about time and pages


def _zone():
	return ZoneInfo(frappe.utils.get_system_timezone())


def utc(value):
	"""A datetime of the site's clock as ISO 8601 in UTC with its offset: the reader's clock is not the site's."""
	if not value:
		return None
	moment = frappe.utils.get_datetime(value)
	return moment.replace(tzinfo=_zone()).astimezone(UTC).isoformat(timespec="seconds")


def since(text):
	"""`modified_since` as the site's own naive clock, from ISO 8601 (a date alone is midnight UTC)."""
	try:
		moment = datetime.fromisoformat(str(text).strip().replace("Z", "+00:00"))
	except ValueError:
		raise invalid("modified_since", "write it as ISO 8601, like 2026-10-31T00:00:00Z") from None
	if moment.tzinfo is None:
		moment = moment.replace(tzinfo=UTC)
	return moment.astimezone(_zone()).replace(tzinfo=None)


def paging(args):
	def number(name, default):
		value = args.get(name)
		return default if value in (None, "") else int(value)

	try:
		page, size = number("page", 1), number("page_size", PAGE_SIZE)
	except ValueError:
		raise invalid("page", "page and page_size are whole numbers") from None
	if page < 1 or not 1 <= size <= PAGE_MAX:
		raise invalid("page_size", f"between 1 and {PAGE_MAX}; page from 1")
	return page, size


def text(args, name):
	"""A text parameter, bounded, or None."""
	value = args.get(name)
	if value in (None, ""):
		return None
	value = str(value).strip()
	if len(value) > MAX_TEXT:
		raise invalid(name, f"{MAX_TEXT} characters at most")
	return value


# ---------------------------------------------------------------------------------------------
# Products


def _present(access, products: dict) -> list:
	"""The products as the access may read them: stock and price only where its scopes say so."""
	codes = list(products)
	levels = quantity.levels(codes, access.stock_warehouses) if access.scope_stock else {}
	prices, currency = (
		catalogue.prices_for(access.customer, access.shop, codes) if access.scope_prices else ({}, None)
	)
	for code, product in products.items():
		product["modified"] = utc(product["modified"])
		if access.scope_stock:
			product["availability"] = levels[code].availability
			if access.stock_as_quantity:
				product["stock"] = quantity.number(levels[code].qty)
		if access.scope_prices:
			price = prices[code]
			product["price"] = None if price is None else flt(price)
			product["currency"] = currency
	return list(products.values())


def list_products(access, args):
	page, size = paging(args)
	filters = {name: text(args, name) for name in ("brand", "model", "code", "item_group", "search")}
	if args.get("modified_since"):
		filters["modified_since"] = since(args["modified_since"])
	with catalogue.in_shop(access.shop):
		total, found = catalogue.find(filters, page, size)
		products = _present(access, catalogue.read(found))
	return {"page": page, "page_size": size, "total": total, "products": products}


def get_product(access, code):
	code = str(code or "").strip()[:MAX_TEXT]
	with catalogue.in_shop(access.shop):
		total, found = catalogue.find({"code": code}, 1, 1)
		products = catalogue.read(found, detail=True)
		if not total or code not in products:
			raise ApiError(
				404, "not_found", "No such product: it is not published in this shop, or the code is wrong."
			)
		return _present(access, products)[0]


# ---------------------------------------------------------------------------------------------
# Orders


ORDER_FIELDS = (
	"name",
	"po_no",
	"status",
	"docstatus",
	"transaction_date",
	"delivery_date",
	"currency",
	"net_total",
	"grand_total",
	"modified",
)


def _orders(access, **filters):
	"""The query of the orders of the key's owner made in the shop of the access, with the filters that were named."""
	order = DocType("Sales Order")
	query = frappe.qb.from_(order).where(order.customer == access.customer)
	for criterion in shop.get_order_filters(access.shop or shop.get_default_name()):
		query = query.where(criterion)
	for field, value in filters.items():
		query = query.where(order[field] > value if field == "modified" else order[field] == value)
	return query, order


def _order(row):
	return {
		"id": row.name,
		"reference": row.po_no or None,
		"status": row.status,
		"submitted": row.docstatus == 1,
		"date": str(row.transaction_date),
		"requested_delivery_date": str(row.delivery_date) if row.delivery_date else None,
		"currency": row.currency,
		"net_total": flt(row.net_total),
		"grand_total": flt(row.grand_total),
		"modified": utc(row.modified),
	}


def get_order(access, order_id):
	query, order = _orders(access, name=str(order_id or "")[:MAX_TEXT])
	row = next(iter(query.select(*[order[field] for field in ORDER_FIELDS]).run(as_dict=True)), None)
	if not row:
		raise ApiError(404, "not_found", "No such order.")
	made = _order(row)
	made["lines"] = [
		{
			"item_code": line.item_code,
			"name": line.item_name,
			"qty": flt(line.qty),
			"unit": line.uom,
			"price": flt(line.rate),
			"amount": flt(line.amount),
		}
		for line in frappe.get_all(
			"Sales Order Item",
			filters={"parent": row.name},
			fields=["item_code", "item_name", "qty", "uom", "rate", "amount"],
			order_by="idx asc",
		)
	]
	return made


def list_orders(access, args):
	page, size = paging(args)
	filters = {}
	if status := text(args, "status"):
		filters["status"] = status
	if reference := text(args, "reference"):
		filters["po_no"] = reference
	if args.get("modified_since"):
		filters["modified"] = since(args["modified_since"])
	query, order = _orders(access, **filters)
	total = query.select(Count(order.name)).run()[0][0]
	found = (
		query.select(*[order[field] for field in ORDER_FIELDS])
		.orderby(order.modified)
		.orderby(order.name)
		.limit(size)
		.offset((page - 1) * size)
		.run(as_dict=True)
	)
	return {"page": page, "page_size": size, "total": total, "orders": [_order(row) for row in found]}
