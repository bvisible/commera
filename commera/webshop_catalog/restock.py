# //// Neoffice — added file (no upstream equivalent)
"""A sold-out product: when it is expected back, and who asked to be told.

ERPNext already knows both delays: the open purchase orders say when pieces arrive, the item how long its supplier takes."""

import datetime
from urllib.parse import urlencode

import frappe
from babel.dates import format_date, format_skeleton
from frappe.query_builder import DocType
from frappe.query_builder.functions import IfNull, Min
from frappe.utils import cint, getdate, today

from commera import closure
from commera.webshop_catalog import sources
from commera.webshop_catalog.quantities import get_reader_locale
from commera.webshop_catalog.stock import get_store_warehouses

SUBSCRIPTION = "OOS Notify Subscription"
CLOSED_ORDERS = ("Closed", "Completed", "Delivered", "Cancelled", "On Hold")
# Beyond this a day and a month could be read as those of this year.
DAYS_WITHOUT_A_YEAR = 330


def describe_supply(variants: list[dict]) -> dict[str, dict]:
	"""{size: {"expected": date, "days": int}}: the return of a sold-out size, the delay of one on order."""
	sold_out = [variant["id"] for variant in variants if not variant.get("available")]
	on_order = [variant["id"] for variant in variants if variant.get("backorder")]
	supply = {code: {"expected": expected} for code, expected in get_return_dates(sold_out).items()}
	for code, days in get_supplier_days(on_order).items():
		supply.setdefault(code, {})["days"] = days
	return supply


def get_return_dates(item_codes: list[str]) -> dict[str, datetime.date]:
	"""The first day a purchase order brings pieces to the store. A day gone by promises nothing."""
	warehouses = get_store_warehouses(sources.get_shop_warehouse())
	if not item_codes or not warehouses:
		return {}
	order, line = DocType("Purchase Order"), DocType("Purchase Order Item")
	# What the supplier confirmed, else what the merchant asked for.
	expected = IfNull(line.expected_delivery_date, line.schedule_date)
	rows = (
		frappe.qb.from_(line)
		.join(order)
		.on(order.name == line.parent)
		.select(line.item_code, Min(expected).as_("expected"))
		.where(
			line.item_code.isin(item_codes)
			& line.warehouse.isin(warehouses)
			& (order.docstatus == 1)
			& order.status.notin(CLOSED_ORDERS)
			& (line.received_qty < line.qty)
			& (IfNull(line.delivered_by_supplier, 0) == 0)
			& (expected >= today())
		)
		.groupby(line.item_code)
	).run(as_dict=True)
	return {row.item_code: getdate(row.expected) for row in rows}


def get_supplier_days(item_codes: list[str]) -> dict[str, int]:
	"""The "Lead Time in days" of the items that have one."""
	if not item_codes:
		return {}
	filters = {"name": ("in", item_codes), "lead_time_days": (">", 0)}
	fields = ["name", "lead_time_days"]
	return {row.name: cint(row.lead_time_days) for row in frappe.get_all("Item", filters, fields)}


def write_day(day: datetime.date) -> str:
	"""15 January, in the reader's language; with its year when it is far away."""
	if (day - getdate()).days > DAYS_WITHOUT_A_YEAR:
		return format_date(day, "long", locale=get_reader_locale())
	return format_skeleton("MMMMd", day, locale=get_reader_locale())


# Who asked


def is_offered() -> bool:
	"""No e-mail leaves while the merchant keeps this one off: the page then promises none."""
	from commera.emails.notifications import is_customer_email_enabled

	return is_customer_email_enabled("back_in_stock")


def get_awaited(item_codes: list[str]) -> set[str]:
	"""The sizes this shopper is already waiting for."""
	if frappe.session.user == "Guest" or not item_codes:
		return set()
	filters = {"user": frappe.session.user, "item": ("in", item_codes), "notified": 0}
	return set(frappe.get_all(SUBSCRIPTION, filters=filters, pluck="item"))


# Telling them


def notify_waiting_shoppers():
	"""Every hour: a bundle whose parts are back, a purchase invoice that receives goods, a supplier's stock read
	again. None of them is one of the vouchers that send the e-mail at once (jobs.py)."""
	from commera.emails.back_in_stock import notify_users_if_item_in_stock

	if not is_offered():
		return
	for item_code in frappe.get_all(SUBSCRIPTION, filters={"notified": 0}, pluck="item", distinct=True):
		notify_users_if_item_in_stock(item_code)


def get_shops(item_code: str) -> dict[str, str]:
	"""{user: shop}: the shop each one asked in. While it is closed they are not told: they stay waiting, and the hourly
	reading above writes to them once it is open again."""
	filters = {"item": item_code, "notified": 0}
	asked = dict(frappe.get_all(SUBSCRIPTION, filters=filters, fields=["user", "shop"], as_list=True))
	closed = {stamp for stamp in set(asked.values()) if closure.is_shop_closed(stamp)}
	return {user: stamp for user, stamp in asked.items() if stamp not in closed}


def get_path(route: str, sizes: list[str], item_code: str) -> str:
	"""The page of the e-mail, open on the size that is back when it has several."""
	return f"/products/{route}" + (f"?{urlencode({'variant': item_code})}" if len(sizes) > 1 else "")


def get_product_for(product: dict, user: str, stamp: str | None) -> dict:
	"""The e-mail shows the public price of the main shop: nobody who pays another one reads it."""
	return product if pays_the_public_price(user, stamp) else {**product, "price": None, "was_price": None}


def pays_the_public_price(user: str, stamp: str | None) -> bool:
	from erpnext.accounts.party import get_default_price_list

	from commera import shop
	from commera.b2b.neo_settings import is_reseller
	from commera.customers.party import get_existing_party_ref

	if shop.get_price_list_of(stamp):
		return False
	party = get_existing_party_ref(user)
	if not party or party[0] != "Customer":
		return True
	customer = frappe.get_cached_doc("Customer", party[1])
	return not (is_reseller(customer, stamp) or get_default_price_list(customer))
