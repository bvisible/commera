# //// Neoffice — added file (no upstream equivalent)
"""The tabs of the orders list, the parcels a cancellation refuses, the delivery of what is in stock."""

import frappe
from babel.dates import format_skeleton
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Count
from frappe.utils.data import cint, flt, getdate

from commera import shop
from commera.api.admin import orders as upstream
from commera.commera_loyalty.cart import TAKEN as CARD_TAKEN
from commera.commera_loyalty.orders import JOURNAL as CARD_JOURNAL
from commera.compat import make_delivery_note
from commera.list_query import parse_list_conditions
from commera.orders import labels, store_returns
from commera.orders.neo_lifecycle import is_pickup, is_ready_for_pickup
from commera.orders.packages import read_order_packages
from commera.orders.picking import build_delivery_note_for_picks, compute_order_pick_ratio
from commera.orders.queries import get_permitted_orders_query
from commera.webshop_catalog import supply
from commera.webshop_catalog.quantities import get_reader_locale


def narrow_orders(search=None, conditions=None, website_profile=None) -> tuple[list, list | None]:
	"""The filters of the search and of the Filter control, shared with the export."""
	filters = parse_list_conditions(conditions, upstream.ORDER_FILTER_FIELDS)
	filters.extend(upstream.WEB_ORDER_FILTERS)
	filters.extend(shop.get_order_filters(website_profile))  # the orders of one shop
	or_filters = (
		[["name", "like", f"%{search}%"], ["customer_name", "like", f"%{search}%"]] if search else None
	)
	return filters, or_filters


def narrow_to_tab(status: str | None, stage: str | None) -> list:
	"""The filters of a tab and of its shipping stage, shared with the export."""
	if not status:
		return []
	if status not in (*upstream.ORDER_TABS, upstream.RETURNS_TAB):
		frappe.throw(_("Unknown orders tab {0}.").format(status))
	filters = [get_tab_condition(status)]
	if status == "to_ship" and stage in ("confirm", "pack"):
		filters.append(["docstatus", "=", int(stage == "pack")])
	if status == "to_collect" and stage in PICKUP_STAGES:
		filters.append(get_pickup_stage_condition(stage))
	return filters


PICKUP_STAGES = ("prepare", "ready")  # inside the "to_collect" tab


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
		return frappe.qb.DocType("Sales Order").name.isin(store_returns.build_open_orders_query())
	return upstream.build_order_tab() == tab


def get_orders_paid_by_card():
	"""The orders a gift card sold without VAT paid whole, as a subquery: it pays by journal
	(commera_loyalty), so no Payment Entry says it."""
	order, journal = frappe.qb.DocType("Sales Order"), frappe.qb.DocType("Journal Entry")
	query = frappe.qb.from_(order).select(order.name)
	if not frappe.get_meta("Sales Order").has_field(CARD_JOURNAL):
		return query.where(order.name.isnull())
	rounded = (order.disable_rounded_total == 0) & (order.rounded_total != 0)
	total = Case().when(rounded, order.rounded_total).else_(order.grand_total)
	return (
		query.join(journal)
		.on(journal.name == order[CARD_JOURNAL])
		.where((journal.docstatus == 1) & (order[CARD_TAKEN] >= total - 0.01))
	)


def get_owing_orders():
	"""The orders with an invoice not paid in full, as a subquery: their gift cards are not made yet."""
	line, invoice = frappe.qb.DocType("Sales Invoice Item"), frappe.qb.DocType("Sales Invoice")
	return (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(line.sales_order)
		.where(line.sales_order.notnull())
		.where((invoice.docstatus == 1) & (invoice.is_return == 0) & (invoice.outstanding_amount > 0))
	)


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
