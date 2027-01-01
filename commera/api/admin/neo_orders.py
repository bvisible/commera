# //// Neoffice — added file (no upstream equivalent)
"""The tabs of the orders list, the parcels a cancellation refuses, the delivery of what is in stock."""

import frappe
from babel.dates import format_skeleton
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils.data import cint, cstr, flt, getdate

from commera import shop
from commera.api.admin import neo_carts, paid_elsewhere
from commera.api.admin import orders as upstream
from commera.checkout.charges import read_order_taxes
from commera.commera_loyalty.points import KIND, MARKER
from commera.neo_order_access import is_no_exchange
from commera.orders import labels, return_sheet, store_returns
from commera.orders.neo_lifecycle import is_pickup, is_ready_for_pickup, is_sent_unpaid
from commera.orders.packages import read_order_packages
from commera.orders.picking import build_delivery_note_for_picks, compute_order_pick_ratio
from commera.orders.queries import get_permitted_orders_query
from commera.orders.unpaid_returns import get_owing_orders  # asked for by orders.py
from commera.platform.compat import make_delivery_note
from commera.platform.list_query import parse_list_conditions
from commera.search.spellings import anywhere
from commera.webshop_catalog import supply
from commera.webshop_catalog.quantities import get_reader_locale

# What a row of the list is made from, here and in its export (admin/order_export.py).
ROW_FIELDS = (
	"name",
	"customer",
	"customer_name",
	"transaction_date",
	"status",
	"grand_total",
	"rounded_total",
	"rounding_adjustment",
	"disable_rounded_total",
	"currency",
	"conversion_rate",
	"total_qty",
	"per_delivered",
	"docstatus",
	"custom_ecommerce_payment_mode",
	"skip_delivery_note",  # see lifecycle.owes_no_delivery
	"custom_is_store_pickup",  # see lifecycle.is_pickup
	"custom_ecommerce_status",  # see refunds.is_cancelled: the list said « Closed », its page « Cancelled »
	"commera_contains_gift_card",  # with the next one: see lifecycle.pick_stage
	"commera_digital_only",
)


def narrow_orders(search=None, conditions=None, website_profile=None) -> tuple[list, list | None]:
	"""The filters of the search and of the Filter control, shared with the export."""
	filters = parse_list_conditions(conditions, upstream.ORDER_FILTER_FIELDS)
	filters.extend(upstream.WEB_ORDER_FILTERS)
	filters.extend(shop.get_order_filters(website_profile))  # the orders of one shop
	or_filters = anywhere("Sales Order", search, ("name", "customer_name")) if search else None
	if found := return_sheet.find_orders(search):  # a return label, scanned or typed
		or_filters = [["name", "in", found]]
	return filters, or_filters


def narrow_to_tab(status: str | None, stage: str | None) -> list:
	"""The filters of a tab and of its shipping stage, shared with the export."""
	if not status or status == neo_carts.TAB:
		return []
	if status not in (*upstream.ORDER_TABS, upstream.RETURNS_TAB):
		frappe.throw(_("Unknown orders tab {0}.").format(status))
	filters = [get_tab_condition(status)]
	if status == "to_ship" and stage in ("confirm", "pack"):
		filters.append(["docstatus", "=", int(stage == "pack")])
	if status == "to_collect" and stage in PICKUP_STAGES:
		filters.append(get_pickup_stage_condition(stage))
	return filters


def is_held_for_its_money(sales_order):
	"""What more orders.is_awaiting_payment asks of an order nobody paid here: no second item of an exchange, not paid at the ERP
	or at the till, and not on account, whose goods leave first."""
	return (
		is_no_exchange(sales_order)
		& paid_elsewhere.is_not_paid_elsewhere(sales_order)
		& ~is_sent_unpaid(sales_order)
	)


PICKUP_STAGES = ("prepare", "ready")  # inside the "to_collect" tab


def read_stage_counts(status: str | None, filters: list, or_filters: list | None, tab_counts: dict) -> dict:
	"""Asked only on the tab that shows them."""
	if status != "to_collect":
		return {}
	return count_pickup_stages(filters, or_filters, tab_counts["to_collect"])


def get_pickup_stage_condition(stage: str):
	"""The pickups to prepare, or those ready and waiting for their buyer."""
	is_ready = is_ready_for_pickup(frappe.qb.DocType("Sales Order"))
	return is_ready if stage == "ready" else is_ready.negate()


def count_pickup_stages(filters: list, or_filters: list | None, total: int) -> dict:
	"""How many of the `total` orders of the "to_collect" tab stand at each of its stages."""
	if not total:
		return dict.fromkeys(PICKUP_STAGES, 0)
	narrowed = [*filters, get_tab_condition("to_collect"), get_pickup_stage_condition("ready")]
	ready = cint(
		get_permitted_orders_query([Count("*")], filters=narrowed, or_filters=or_filters).run()[0][0]
	)
	return {"prepare": total - ready, "ready": ready}


def count_orders_with_returns(filters: list, or_filters: list | None) -> int:
	"""None for who may not read the requests."""
	if not store_returns.may_read():
		return 0
	narrowed = [*filters, get_tab_condition(upstream.RETURNS_TAB)]
	return cint(get_permitted_orders_query([Count("*")], filters=narrowed, or_filters=or_filters).run()[0][0])


def get_tab_condition(tab: str):
	"""The orders of one tab, as a condition."""
	if tab == upstream.RETURNS_TAB:
		return store_returns.waits_for_the_store(frappe.qb.DocType("Sales Order"))
	return upstream.build_order_tab() == tab


def offers_swiss_post(order, packages: list) -> bool:
	"""Whether a package being packed can get a Swiss Post label (orders/labels.py)."""
	if is_pickup(order):
		return False
	return any(package["status"] == "in_progress" for package in packages) and labels.is_offered(order)


def refuse_order_with_a_labelled_package(order):
	"""This ships the whole order on a delivery note of its own, whatever is being packed: a Swiss Post label
	paid for a package would stay behind, and its number would never reach the buyer."""
	for package in read_order_packages(order.name, order.items, for_update=True)[0]:
		if package["status"] == "in_progress" and package["label"]:
			frappe.throw(
				_(
					"Package {0} already has its Swiss Post label. Open the order and ship the package."
				).format(package["no"])
			)


def make_delivery_note_of_what_is_there(order):
	"""The whole order, less what a supplier still owes."""
	unfulfilled = read_order_packages(order.name, order.items)[1]
	remaining = {row["so_detail"]: flt(row["qty"]) for row in unfulfilled}
	if not any(held.is_supplier for held in supply.read_line_supply(order.name).values()):
		return make_delivery_note(order.name)

	shippable = supply.get_shippable(order.name, remaining)
	if not shippable:
		frappe.throw(_("These items are still expected from the supplier."))
	# a part-shipment note carries the lines that can ship; what the supplier still owes waits (webshop_catalog/supply.py).
	# The note carries only its share of the order's fixed charges, as a part-shipment does.
	ratio = compute_order_pick_ratio(order, remaining, shippable)
	return build_delivery_note_for_picks(order, shippable, ratio)


# Added
def write_short_day(day, today) -> str:
	"""24 nov. or Nov 24, with its year when it is not this one."""
	day = getdate(day)
	return format_skeleton("MMMd" if day.year == today.year else "yMMMd", day, locale=get_reader_locale())


def read_with_its_taxes(order) -> frappe._dict:
	"""An order read without its tax rows, with them: its discount is said before the tax they add. The points, a row of
	them too, are listed apart by the screen."""
	rows = read_order_taxes([order.name]).get(cstr(order.name), [])
	return frappe._dict(order, taxes=[row for row in rows if row.get(MARKER) != KIND])
