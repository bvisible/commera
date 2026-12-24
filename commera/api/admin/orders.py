# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import re

import frappe
from babel.dates import format_skeleton  # //// Neoffice
from frappe import _
from frappe.query_builder import Case, Order
from frappe.query_builder.functions import Coalesce, Count, Min, Sum
from frappe.utils import get_fullname
from frappe.utils.data import add_days, cint, cstr, flt, getdate, strip_html  # //// Neoffice

from commera import shop, telemetry  # //// Neoffice
from commera.api.admin.inventory import get_inventory
from commera.api.admin.plugins import query_deliveries
from commera.cart_charges import get_order_charge_lines
from commera.catalog.publish import get_unpublishable_options
from commera.commera_b2b.offline import PICKUP  # //// Neoffice — see is_awaiting_payment
from commera.commera_loyalty.cart import TAKEN as CARD_TAKEN  # //// Neoffice
from commera.commera_loyalty.orders import JOURNAL as CARD_JOURNAL  # //// Neoffice
from commera.commera_loyalty.points import as_discount_rows  # //// Neoffice
from commera.compat import make_delivery_note
from commera.core import latest_committed_reads
from commera.discounts.allocations import get_allocations, get_discount_rows, get_order_discount_rows
from commera.list_query import get_list_order_by, parse_list_conditions
from commera.notifications import get_invoice_print_format
from commera.order_access import NOT_A_PLACEHOLDER  # //// Neoffice
from commera.orders import (  # //// Neoffice — the label, the pickup, the buyers' returns
	labels,
	pickup,
	store_returns,
)
from commera.orders.lifecycle import (
	MAX_PAGE_LENGTH,
	PAGE_LENGTH,
	SETTLED_STAGES,
	describe_progress,
	describe_state,
	get_in_transit_orders,
	get_manually_delivered_orders,
	get_orders_by_latest_shipment,
	get_returned_orders,
	get_unshipped_orders,
	is_pickup,  # //// Neoffice
	is_ready_for_pickup,  # //// Neoffice
	owes_no_delivery,  # //// Neoffice
	read_order,
	read_order_lifecycles,
	refuse_pickup,  # //// Neoffice
	refuse_without_delivery,  # //// Neoffice
)
from commera.orders.packages import (
	FULFILMENT_LOG_SUBJECT,
	attach_package_label_revisions,
	build_label_order_context,
	get_company_ship_from_address,
	get_order_phone,
	get_shipping_address,
	log_fulfilment_event,
	payable_total,
	read_fulfilment_events,
	read_order_packages,
)
from commera.orders.payments import (
	can_record_payment,
	describe_payment_method,
	describe_payment_state,
	format_order_payments_detail,
	payment_read_scope,
	read_credited_off,  # //// Neoffice
	read_orders_payments_batch,
	read_paid_orders,
	zero_due_orders_query,
)
from commera.orders.picking import (  # //// Neoffice — ships what arrived (upstream: not imported here)
	build_delivery_note_for_picks,
	compute_order_pick_ratio,
)
from commera.orders.queries import get_permitted_orders_query, is_webshop_order
from commera.orders.status import get_lines_the_store_ships
from commera.sdk import STORE_ORDER_TYPE  # //// Neoffice
from commera.store_config import get_store_currency
from commera.webshop_catalog import supply  # //// Neoffice
from commera.webshop_catalog.quantities import get_reader_locale  # //// Neoffice

# How many rows each Home panel shows before it sends the owner to the full screen.
OVERVIEW_PANEL_LENGTH = 5
OVERVIEW_WINDOW_DAYS = 30


# //// Neoffice — these screens are the website's. Upstream listed every order of the company here, desk
# //// and till included, while Home's revenue counted website orders only.
WEB_ORDER_FILTERS = (["order_type", "=", STORE_ORDER_TYPE], NOT_A_PLACEHOLDER)

# The columns the merchant can sort the list by, and the Sales Order fields behind them.
ORDER_SORT_FIELDS = {"date": "transaction_date", "total": "grand_total", "customer": "customer_name"}

# The Orders screen's tabs besides All. Every order is in exactly one; see build_order_tab.
# //// Neoffice — "to_collect": to prepare, or ready and waiting for its buyer in store.
ORDER_TABS = ("to_ship", "to_collect", "unpaid", "shipped", "closed")
# //// Neoffice — a tab across the others: the orders with a return the store has to answer or to receive.
RETURNS_TAB = "returns"

# What the Filter control on the Orders screen may narrow by.
ORDER_FILTER_FIELDS = ("transaction_date", "customer", "grand_total", "custom_ecommerce_payment_mode")

# //// Neoffice — what a row of the list is made from, named here for its export too (admin/order_export.py).
ORDER_ROW_FIELDS = (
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
	"custom_is_store_pickup",  # //// Neoffice — see lifecycle.is_pickup
)


def narrow_orders(search=None, conditions=None, website_profile=None) -> tuple[list, list | None]:
	"""//// Neoffice — the filters of the search and of the Filter control, shared with the export."""
	filters = parse_list_conditions(conditions, ORDER_FILTER_FIELDS)
	filters.extend(WEB_ORDER_FILTERS)
	filters.extend(shop.get_order_filters(website_profile))  # the orders of one shop
	or_filters = (
		[["name", "like", f"%{search}%"], ["customer_name", "like", f"%{search}%"]] if search else None
	)
	return filters, or_filters


def narrow_to_tab(status: str | None, stage: str | None) -> list:
	"""//// Neoffice — the filters of a tab and of its shipping stage, shared with the export."""
	if not status:
		return []
	if status not in (*ORDER_TABS, RETURNS_TAB):
		frappe.throw(_("Unknown orders tab {0}.").format(status))
	filters = [get_tab_condition(status)]
	if status == "to_ship" and stage in ("confirm", "pack"):
		filters.append(["docstatus", "=", int(stage == "pack")])
	if status == "to_collect" and stage in PICKUP_STAGES:  # //// Neoffice
		filters.append(get_pickup_stage_condition(stage))
	return filters


PICKUP_STAGES = ("prepare", "ready")  # //// Neoffice — inside the "to_collect" tab


def get_pickup_stage_condition(stage: str):
	"""//// Neoffice — the pickups to prepare, or those ready and waiting for their buyer."""
	is_ready = is_ready_for_pickup(frappe.qb.DocType("Sales Order"))
	return is_ready if stage == "ready" else is_ready.negate()


def count_pickup_stages(filters: list, or_filters: list | None, total: int) -> dict:
	"""//// Neoffice — how many of the `total` orders of the "to_collect" tab stand at each of its stages."""
	if not total:
		return dict.fromkeys(PICKUP_STAGES, 0)
	narrowed = [*filters, get_tab_condition("to_collect"), get_pickup_stage_condition("ready")]
	ready = cint(
		get_permitted_orders_query([Count("*")], filters=narrowed, or_filters=or_filters).run()[0][0]
	)
	return {"prepare": total - ready, "ready": ready}


@frappe.whitelist()
@frappe.read_only()
def get_orders(
	status: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	sort_by: str = "date",
	sort_order: str = "desc",
	conditions: list | str | None = None,
	stage: str | None = None,
	website_profile: str | None = None,  # //// Neoffice — several shops
):
	"""The whole Orders screen in one call. `status` is one of ORDER_TABS, or empty for All;
	`website_profile` narrows to one shop."""
	frappe.has_permission("Sales Order", ptype="read", throw=True)
	order_by = get_list_order_by(ORDER_SORT_FIELDS, sort_by, sort_order)
	# //// Neoffice — upstream's own lines, moved to narrow_orders and narrow_to_tab: the export narrows the same way.
	tab_filters = narrow_to_tab(status, stage)
	filters, or_filters = narrow_orders(search, conditions, website_profile)

	tab_counts = count_orders_by_tab(filters, or_filters)
	# //// Neoffice — counted apart: the other tabs add up to All, this one crosses them.
	total = sum(tab_counts.values())
	tab_counts[RETURNS_TAB] = count_orders_with_returns(filters, or_filters)
	# //// Neoffice — asked only on the tab that shows them
	stage_counts = (
		count_pickup_stages(filters, or_filters, tab_counts["to_collect"]) if status == "to_collect" else {}
	)
	filters.extend(tab_filters)  # //// Neoffice — see narrow_to_tab
	if status:
		total = tab_counts[status]
	if len(tab_filters) > 1:  # //// Neoffice — a shipping stage inside the tab
		total = get_permitted_orders_query([Count("*")], filters=filters, or_filters=or_filters).run()[0][0]

	orders = frappe.get_list(
		"Sales Order",
		filters=filters,
		or_filters=or_filters,
		fields=list(ORDER_ROW_FIELDS),  # //// Neoffice
		order_by=order_by,
		start=cint(start),
		page_length=min(cint(page_length) or PAGE_LENGTH, MAX_PAGE_LENGTH),
	)
	if not orders:
		return {
			"orders": [],
			"total": total,
			"tab_counts": tab_counts,
			"stage_counts": stage_counts,
		}  # //// Neoffice

	order_names = [row.name for row in orders]
	sales_order_item = frappe.qb.DocType("Sales Order Item")
	item_counts = {
		row.parent: flt(row.total_qty)
		for row in (
			frappe.qb.from_(sales_order_item)
			.select(sales_order_item.parent, Sum(sales_order_item.qty).as_("total_qty"))
			.where(sales_order_item.parent.isin(order_names))
			.groupby(sales_order_item.parent)
			.run(as_dict=True)
		)
	}

	lifecycles = read_order_lifecycles(order_names)
	paid_orders = read_paid_orders(order_names, orders=orders, permitted_payments=payment_read_scope())
	return_states = store_returns.read_row_states(order_names)  # //// Neoffice

	return {
		"orders": [
			# //// Neoffice — `return_state`: what the buyer's request waits for
			{
				**get_order_row(
					row, lifecycles.get(cstr(row.name)), paid_orders, item_counts.get(row.name, 0)
				),
				"return_state": return_states.get(cstr(row.name)),
			}
			for row in orders
		],
		"total": total,
		"tab_counts": tab_counts,
		"stage_counts": stage_counts,  # //// Neoffice
	}


def count_orders_by_tab(filters: list, or_filters: list | None) -> dict:
	"""How many orders each tab holds under the screen's search and filters, in one query."""
	tab = build_order_tab()
	rows = (
		get_permitted_orders_query(
			[tab.as_("tab"), Count("*").as_("count")], filters=filters, or_filters=or_filters
		)
		.groupby(tab)
		.run(as_dict=True)
	)
	counts = dict.fromkeys(ORDER_TABS, 0)
	counts.update({row.tab: cint(row.count) for row in rows})
	return counts


def count_orders_with_returns(filters: list, or_filters: list | None) -> int:
	"""//// Neoffice — none for who may not read the requests."""
	if not store_returns.may_read():
		return 0
	narrowed = [*filters, get_tab_condition(RETURNS_TAB)]
	return cint(get_permitted_orders_query([Count("*")], filters=narrowed, or_filters=or_filters).run()[0][0])


def get_tab_condition(tab: str):
	"""//// Neoffice — the orders of one tab, as a condition."""
	if tab == RETURNS_TAB:
		return frappe.qb.DocType("Sales Order").name.isin(store_returns.build_open_orders_query())
	return build_order_tab() == tab


def build_order_tab():
	"""Each order's one tab, pick_stage in SQL: closed (cancelled, returned, delivered, closed), shipped (all
	out, not delivered), unpaid (no payment, not COD), else to_ship (incl. unconfirmed COD, part-shipped)."""
	# //// Neoffice — an order collected in store is never shipped: "to_collect" until it is handed over, then closed.
	sales_order = frappe.qb.DocType("Sales Order")
	# //// Neoffice — the words of a pickup, in the place of upstream's two literals below
	collected = sales_order.custom_is_store_pickup == 1
	to_ship = Case().when(collected, "to_collect").else_("to_ship")
	shipped = Case().when(collected, "closed").else_("shipped")
	part_shipped = (
		(sales_order.per_delivered > 0) & (sales_order.per_delivered < 100) & (sales_order.status != "Closed")
	)

	def carrier_says(stage):
		return sales_order.name.isin(get_orders_by_latest_shipment(stage))

	return (
		Case()
		.when(sales_order.docstatus == 2, "closed")
		.when(
			(sales_order.status != "Closed") & sales_order.name.isin(get_unshipped_orders()), to_ship
		)  # ////
		.when(sales_order.name.isin(get_in_transit_orders()), shipped)  # ////
		.when(sales_order.name.isin(get_returned_orders()), "closed")
		.when(
			(sales_order.per_delivered >= 100) & sales_order.name.isin(get_manually_delivered_orders()),
			"closed",
		)
		.when(carrier_says("returned"), "closed")
		.when(~part_shipped & carrier_says("delivered"), "closed")
		.when(~part_shipped & carrier_says("shipped"), shipped)  # ////
		# //// Neoffice — gift cards alone: once paid, the order is done (lifecycle.owes_no_delivery)
		.when(
			(sales_order.skip_delivery_note == 1)
			& (sales_order.status != "Closed")
			& (is_awaiting_payment(sales_order) | sales_order.name.isin(get_owing_orders())),
			"unpaid",
		)
		.when((sales_order.skip_delivery_note == 1) & (sales_order.status == "Completed"), "closed")
		.when((sales_order.status == "Completed") | (sales_order.per_delivered >= 100), shipped)  # ////
		.when(sales_order.status == "Closed", "closed")
		.when(is_awaiting_payment(sales_order), "unpaid")
		.else_(to_ship)  # ////
	)


def is_awaiting_payment(sales_order):
	"""The SQL twin of describe_payment_state's "Payment pending"."""
	return (
		Coalesce(sales_order.custom_ecommerce_payment_mode, "").notin(
			["COD", PICKUP]
		)  # //// Neoffice — PICKUP
		& sales_order.name.notin(build_paid_orders_query())
		& sales_order.name.notin(zero_due_orders_query())
		& sales_order.name.notin(get_orders_paid_by_card())  # //// Neoffice
	)


def get_orders_paid_by_card():
	"""//// Neoffice — the orders a gift card sold without VAT paid whole, as a subquery: it pays by journal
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
	"""//// Neoffice — the orders with an invoice not paid in full, as a subquery: their gift cards are not made yet."""
	line, invoice = frappe.qb.DocType("Sales Invoice Item"), frappe.qb.DocType("Sales Invoice")
	return (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(line.sales_order)
		.where(line.sales_order.notnull())
		.where((invoice.docstatus == 1) & (invoice.is_return == 0) & (invoice.outstanding_amount > 0))
	)


def get_order_row(order, lifecycle, paid_orders: dict, item_count: float) -> dict:
	"""One row of the Orders list."""
	lifecycle = lifecycle or frappe._dict()
	payment_state = describe_payment_state(order, paid_orders)
	return {
		"name": order.name,
		"customer": order.customer_name or order.customer,
		"placed_on": order.transaction_date,
		"status": order.status,
		"state": describe_state(order, lifecycle, payment_state),
		"payment_state": payment_state,
		"total": payable_total(order),
		"currency": order.currency,
		"item_count": item_count,
		"payment_mode": order.custom_ecommerce_payment_mode,
		"payment_method": describe_payment_method(order.custom_ecommerce_payment_mode),
		"deliveries": lifecycle.get("printable_delivery_notes") or [],
	}


def build_order_invoices_query():
	"""Submitted Sales Invoices joined to the Sales Order they were raised against, nothing selected yet.
	A payment's reference points at the invoice, never the order - so this walks Sales Invoice Item.sales_order."""
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	return (
		frappe.qb.from_(sales_invoice_item)
		.join(sales_invoice)
		.on(sales_invoice_item.parent == sales_invoice.name)
		.where(sales_invoice.docstatus == 1)
	)


def read_order_invoices(order_name: str | int) -> list:
	"""Submitted Sales Invoices for one order, newest first; credit notes excluded - the return mapper copies
	`sales_order` onto them too. `creation` is selected: Postgres rejects a DISTINCT ordered by a column it lacks."""
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	rows = (
		build_order_invoices_query()
		.select(sales_invoice.name, sales_invoice.creation)
		.distinct()
		.where(sales_invoice_item.sales_order == order_name)
		.where(sales_invoice.is_return == 0)
		.orderby(sales_invoice.creation, order=Order.desc)
	).run(as_dict=True)
	return [cstr(row.name) for row in rows]


def build_order_receipts_query():
	"""Submitted 'Receive' Payment Entries joined to the order behind their invoice, nothing selected yet.
	A payment's reference points at the invoice, never the order."""
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	payment_entry_reference = frappe.qb.DocType("Payment Entry Reference")
	payment_entry = frappe.qb.DocType("Payment Entry")
	return (
		build_order_invoices_query()
		.join(payment_entry_reference)
		.on(
			(payment_entry_reference.reference_doctype == "Sales Invoice")
			& (payment_entry_reference.reference_name == sales_invoice.name)
		)
		.join(payment_entry)
		.on(payment_entry_reference.parent == payment_entry.name)
		.where(payment_entry.docstatus == 1)
		.where(payment_entry.payment_type == "Receive")
		# A NULL in a NOT IN subquery makes the whole predicate NULL and drops every order.
		.where(sales_invoice_item.sales_order.notnull())
	)


def build_paid_orders_query():
	"""Every Sales Order with at least one received payment, as a subquery."""
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	return build_order_receipts_query().select(sales_invoice_item.sales_order).distinct()


def get_order_charges(order):
	charge_lines = get_order_charge_lines(order.name, order.shipping_rule)

	precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	shipping = flt(charge_lines["shipping"], precision)
	cod_charge = flt(charge_lines["cod_charge"], precision)
	plugin_fees = charge_lines["plugin_fees"]
	plugin_fee_total = flt(sum(fee["amount"] for fee in plugin_fees), precision)
	loyalty = flt(charge_lines["loyalty"], precision)  # //// Neoffice — the points' line, below zero
	return {
		"loyalty": loyalty,  # //// Neoffice
		"shipping": shipping,
		"cod_charge": cod_charge,
		"plugin_fees": plugin_fees,
		# //// Neoffice — the points are not a tax
		"tax": flt(
			flt(order.total_taxes_and_charges) - shipping - cod_charge - plugin_fee_total - loyalty, precision
		),
	}


def order_return_options(name, state):
	from commera.orders.returns import eligible_quantities, return_rows

	if state not in (
		"delivered",
		"returned",
		"partially_returned",
		"shipped",
		"partly_fulfilled",
	) or not frappe.has_permission("Delivery Note", "read"):
		return {}
	rows = return_rows(name)
	notes = {row.parent for row in rows if row.qty < 0}
	visible = (
		frappe.get_list("Delivery Note", filters={"name": ["in", list(notes)]}, fields=["name", "docstatus"])
		if notes
		else []
	)
	eligible = eligible_quantities(rows) if frappe.has_permission("Delivery Note", "create") else {}
	return {"eligible": eligible, "notes": visible}


@frappe.whitelist()
@frappe.read_only()
def get_order(sales_order: str):
	"""Everything one order's screen needs, in one call."""
	frappe.has_permission("Sales Order", doc=sales_order, ptype="read", throw=True)
	order = read_order(sales_order)
	order_key = cstr(order.name)
	lifecycle = order.lifecycle
	charges = get_order_charges(order)
	permitted_payments = payment_read_scope()
	invoices_by_order: dict[str, list[str]] = {}
	allocated_by_order = read_orders_payments_batch(
		[order.name],
		orders={order_key: order},
		permitted_payments=permitted_payments,
		invoices_out=invoices_by_order,
	)
	paid_orders = read_paid_orders(
		[order.name],
		orders={order_key: order},
		permitted_payments=permitted_payments,
		allocated_by_order=allocated_by_order,
	)
	payment = paid_orders.get(order_key) or frappe._dict(received=0.0, refunded=0.0)
	payment_state = describe_payment_state(order, paid_orders)
	state = describe_state(order, lifecycle, payment_state)
	allocations = get_allocations(order)
	has_delivery_notes = bool(lifecycle.get("delivery_notes") or lifecycle.get("has_draft_delivery_note"))
	packages, unfulfilled_lines = read_order_packages(
		order.name,
		order.lines,
		order_status=order.custom_ecommerce_status or "",
		has_delivery_notes=has_delivery_notes,
	)
	# //// Neoffice — each line's stock, and the units its supplier still owes.
	line_supply = supply.read_line_supply(order.name)
	supply.split_waiting(order.name, unfulfilled_lines, line_supply)
	can_read_payments = frappe.has_permission("Payment Entry", ptype="read")
	payments = (
		format_order_payments_detail(
			allocated_by_order.get(order_key),
			fallback_method=describe_payment_method(order.custom_ecommerce_payment_mode),
		)
		if can_read_payments
		else []
	)
	refunds = sorted(payment.get("refunds", []), key=lambda refund: refund["date"])
	paid_amount = flt(payment.received)
	credited_off = read_credited_off([order.name]).get(order_key, 0.0)  # //// Neoffice
	order_precision = frappe.get_precision("Sales Order", "grand_total", order.currency)
	phone = get_order_phone(order)
	shipping_address = get_shipping_address(order)
	company_name = (
		frappe.get_cached_value("Commera Settings", "Commera Settings", "store_name") or order.company
	)
	company_address = get_company_ship_from_address(order)
	attach_package_label_revisions(
		packages,
		build_label_order_context(
			order,
			packages,
			unfulfilled_lines,
			paid_amount,
			company_name=company_name,
			company_address=company_address,
			shipping_address=shipping_address,
			phone=phone,
		),
	)
	logged_rows, latest_comment_row = read_order_comments(order.name)
	fulfilment_events = read_fulfilment_events(order.name, order, payments, packages, logged_rows=logged_rows)
	return_requests = store_returns.describe_requests(order.name)  # //// Neoffice
	fulfilment_events.extend(return_requests["events"])  # //// Neoffice

	return {
		"name": order.name,
		"customer": order.customer_name or order.customer,
		"customer_id": order.customer,
		"email": order.contact_email,
		"phone": phone,
		"placed_on": order.transaction_date,
		"placed_at": cstr(order.creation),
		"status": order.status,
		"state": state,
		"progress": describe_progress(order, lifecycle, state["key"]),  # //// Neoffice — the state
		"currency": order.currency,
		"total": flt(order.total),
		"net_total": flt(order.net_total),
		"shipping": charges["shipping"],
		# //// Neoffice — the order read here has no tax rows: the points come from its charges, before the gift card
		"order_discounts": sorted(
			[*get_order_discount_rows(order), *as_discount_rows(-charges["loyalty"])],
			key=lambda row: row.get("kind") == "gift_card",
		),
		"shipping_discounts": get_discount_rows(allocations, ("Shipping",)),
		# The delivery option the shopper actually chose and paid for. Empty on an order placed
		# before the shipping connector was installed, or one that took the flat Shipping Rule.
		"delivery_option": order.custom_delivery_option,
		"cod_charge": charges["cod_charge"],
		"plugin_fees": charges["plugin_fees"],
		"tax": charges["tax"],
		"total_taxes_and_charges": flt(order.total_taxes_and_charges),
		"grand_total": flt(order.grand_total),
		"payable_total": payable_total(order),
		"rounding_adjustment": flt(payable_total(order) - order.grand_total, order_precision),
		# //// Neoffice — as get_order_due counts it: record_payment refuses another amount than its own.
		"amount_due": max(0, flt(payable_total(order) - credited_off - paid_amount, order_precision)),
		"is_cod": order.custom_ecommerce_payment_mode == "COD",
		"payment_mode": order.custom_ecommerce_payment_mode,
		"payment_method": describe_payment_method(order.custom_ecommerce_payment_mode),
		"payment_state": payment_state,
		"paid_amount": paid_amount,
		"can_record_payment": can_record_payment(order.name),
		"returns": order_return_options(order.name, state["key"]),
		"return_requests": return_requests["open"],  # //// Neoffice — waiting for the store
		"payments": payments,
		"refunded_amount": flt(payment.refunded),
		"refunded_on": refunds[-1]["date"] if refunds else None,
		"refunds": refunds,
		"shipping_address": shipping_address,
		"company_name": company_name,
		"company_address": company_address,
		"po_no": order.po_no or None,
		"b2b_quote": order.get("commera_b2b_quote") or None,
		"customer_summary": get_customer_summary(order.customer),
		"tags": order.tags,
		"can_fulfil": can_fulfil_order(order, state),
		"owes_no_delivery": owes_no_delivery(order),  # //// Neoffice — the page offers nothing to ship
		"items": [
			{
				"so_detail": row.name,
				"item_code": row.item_code,
				"title": row.product_title or row.item_name,
				"item_name": row.item_name,
				"option": row.option,
				"size": row.size,
				"qty": flt(row.qty),
				"delivered_qty": flt(row.delivered_qty),
				"delivered_by_supplier": cint(row.delivered_by_supplier),
				"rate": flt(row.rate),
				"amount": flt(row.amount),
				"image": row.image,
				"discounts": get_discount_rows(allocations, line=row.idx),
				# //// Neoffice — the line's stock, its expected date and its purchase orders.
				"source": line_supply.get(row.name),
			}
			for row in order.lines
		],
		"packages": packages,
		"pickup": pickup.describe_pickup(order, packages, unfulfilled_lines),  # //// Neoffice
		"swiss_post": offers_swiss_post(order, packages),  # //// Neoffice
		"unfulfilled_lines": [] if owes_no_delivery(order) else unfulfilled_lines,  # //// Neoffice
		"fulfilment_events": fulfilment_events,
		"deliveries": lifecycle.get("printable_delivery_notes") or [],
		"invoices": invoices_by_order.get(order_key, []),
		"invoice_print_format": get_invoice_print_format(),
		"plugin_failures": get_order_plugin_failures(order.name),
		"latest_comment": format_latest_comment(latest_comment_row),
	}


def offers_swiss_post(order, packages: list) -> bool:
	"""//// Neoffice — whether a package being packed can get a Swiss Post label (orders/labels.py)."""
	if is_pickup(order):
		return False
	return any(package["status"] == "in_progress" for package in packages) and labels.is_offered(order)


def read_order_comments(sales_order: str) -> tuple[list, dict | None]:
	"""Fetch fulfilment log entries and the newest staff comment in a single tabComment query."""
	comment = frappe.qb.DocType("Comment")
	rows = (
		frappe.qb.from_(comment)
		.select(
			comment.name,
			comment.comment_type,
			comment.subject,
			comment.content,
			comment.owner,
			comment.creation,
		)
		.where(comment.reference_doctype == "Sales Order")
		.where(comment.reference_name == sales_order)
		.where(
			(comment.comment_type == "Comment")
			| ((comment.comment_type == "Info") & (comment.subject == FULFILMENT_LOG_SUBJECT))
		)
		.orderby(comment.creation, order=Order.desc)
		.run(as_dict=True)
	)
	logged_rows = [row for row in rows if row.comment_type == "Info"]
	latest_comment = next((row for row in rows if row.comment_type == "Comment"), None)
	return logged_rows, latest_comment


def format_latest_comment(row) -> dict | None:
	if not row:
		return None
	# Tags become spaces first: strip_html alone runs "</p><p>" paragraphs together.
	text = " ".join(strip_html(re.sub(r"<[^>]*>", " ", row.content or "")).split())
	return {"text": text, "author": get_fullname(row.owner), "at": row.creation} if text else None


def get_latest_comment(sales_order: str) -> dict | None:
	"""The team's newest comment on the order, as one line of plain text."""
	comments = frappe.get_all(
		"Comment",
		filters={
			"reference_doctype": "Sales Order",
			"reference_name": sales_order,
			"comment_type": "Comment",
		},
		fields=["content", "owner", "creation"],
		order_by="creation desc",
		limit=1,
	)
	return format_latest_comment(comments[0]) if comments else None


def get_customer_summary(customer: str) -> dict:
	"""How many webshop orders the customer placed, how many were refunded in full, and what they spent,
	the figure the customer page shows."""
	# customer_payments.py imports this module, so the import stays local.
	from commera.api.admin.customer_payments import (
		build_order_count_term,
		read_customer_payment_metrics_batch,
	)

	summary = {"orders": build_order_count_term(customer).run()[0][0], "currency": get_store_currency()}
	if frappe.has_permission("Payment Entry", ptype="read"):
		spent, refunded_orders = read_customer_payment_metrics_batch([customer]).get(customer, (0.0, 0))
		summary["spent"] = spent
		summary["refunded_orders"] = refunded_orders
	return summary


def get_order_plugin_failures(sales_order: str) -> list:
	commera_event = frappe.qb.DocType("Commera Event")
	delivery = frappe.qb.DocType("Commera Event Delivery")
	return query_deliveries(
		(commera_event.reference_doctype == "Sales Order")
		& (commera_event.reference_name == sales_order)
		& (delivery.status == "Failed")
	)


def can_fulfil_order(order, state) -> bool:
	"""Whether there is anything left for the owner to ship. per_delivered alone is not the answer: a
	return resets it, so a returned order used to offer a live "Fulfil order" button."""
	return (
		cint(order.docstatus) == 1
		and not owes_no_delivery(order)  # //// Neoffice
		and not is_pickup(order)  # //// Neoffice — handed over at the counter (orders/pickup.py)
		and flt(order.per_delivered) < 100
		and state["key"] not in SETTLED_STAGES
		and bool(get_lines_the_store_ships(order.lines))
	)


@frappe.whitelist(methods=["POST"])
def confirm_order(sales_order: str):
	frappe.has_permission("Sales Order", doc=sales_order, ptype="submit", throw=True)

	order = frappe.get_doc("Sales Order", sales_order)
	if order.docstatus != 0:
		frappe.throw(_("Only an order waiting for confirmation can be confirmed."))
	order.submit()
	first_name = (order.customer_name or order.customer or "").split(" ")[0]
	log_fulfilment_event(
		order.name,
		_("Confirmed order for {0}").format(first_name or order.customer),
		"lucide-phone",
	)

	return {"sales_order": order.name}


@frappe.whitelist(methods=["POST"])
def fulfil_order(sales_order: str):
	"""Ship what is still outstanding on an order."""
	frappe.has_permission("Sales Order", doc=sales_order, ptype="submit", throw=True)
	frappe.has_permission("Delivery Note", ptype="create", throw=True)

	with latest_committed_reads():
		order = frappe.get_doc("Sales Order", sales_order, for_update=True)
	if order.docstatus != 1:
		frappe.throw(_("Only a confirmed order can be shipped."))
	refuse_without_delivery(order)  # //// Neoffice
	refuse_pickup(order)  # //// Neoffice
	if flt(order.per_delivered) >= 100:
		frappe.throw(_("This order has already been shipped."))
	if not get_lines_the_store_ships(order.items):
		frappe.throw(_("The items left on this order are shipped by their supplier, not from your store."))

	# A screen left open on a stale list can still reach here, so enforce and not just hide.
	lifecycle = read_order_lifecycles([order.name]).get(cstr(order.name), frappe._dict())
	state = describe_state(order, lifecycle)
	if state["key"] in SETTLED_STAGES:
		frappe.throw(_("This order is already {0} and needs nothing shipped.").format(state["label"]))

	if lifecycle.get("has_return"):
		from commera.orders.fulfilment_actions import fulfil_order_items

		return fulfil_order_items(sales_order)

	refuse_order_with_a_labelled_package(order)  # //// Neoffice
	# //// Neoffice — a supplier's goods not received yet stay off the delivery note.
	delivery_note = make_delivery_note_of_what_is_there(order)
	delivery_note.insert()
	supply.refuse_short_stock(delivery_note)  # //// Neoffice — the refusal names the short line
	delivery_note.submit()
	telemetry.capture("order_fulfilled")

	return {"delivery_note": delivery_note.name}


def refuse_order_with_a_labelled_package(order):
	"""//// Neoffice — this ships the whole order on a delivery note of its own, whatever is being packed: a Swiss Post label
	paid for a package would stay behind, and its number would never reach the buyer."""
	for package in read_order_packages(order.name, order.items, for_update=True)[0]:
		if package["status"] == "in_progress" and package["label"]:
			frappe.throw(
				_(
					"Package {0} already has its Swiss Post label. Open the order and ship the package."
				).format(package["no"])
			)


def make_delivery_note_of_what_is_there(order):
	"""//// Neoffice — the whole order, less what a supplier still owes."""
	unfulfilled = read_order_packages(order.name, order.items)[1]
	remaining = {row["so_detail"]: flt(row["qty"]) for row in unfulfilled}
	if not any(held.is_supplier for held in supply.read_line_supply(order.name).values()):
		return make_delivery_note(order.name)

	shippable = supply.get_shippable(order.name, remaining)
	if not shippable:
		frappe.throw(_("These items are still expected from the supplier."))
	# //// Neoffice — a part-shipment note carries the lines that can ship; what the supplier still owes waits (webshop_catalog/supply.py).
	# The note carries only its share of the order's fixed charges, as a part-shipment does.
	ratio = compute_order_pick_ratio(order, remaining, shippable)
	return build_delivery_note_for_picks(order, shippable, ratio)


@frappe.whitelist()
@frappe.read_only()
def get_overview(order_status: str | None = None):
	"""The whole Home screen in one call. `order_status` narrows only the recent-orders panel; the
	figures cover every order the user may read."""
	frappe.has_permission("Sales Order", ptype="read", throw=True)
	frappe.has_permission("Item", ptype="read", throw=True)

	today = getdate()
	window_start = add_days(today, -(OVERVIEW_WINDOW_DAYS - 1))
	previous_start = add_days(window_start, -OVERVIEW_WINDOW_DAYS)
	previous_end = add_days(window_start, -1)

	current_window = read_sales_window(window_start, today)
	previous_window = read_sales_window(previous_start, previous_end)

	# The same orders as the list's To ship tab, so the figure and the tab never disagree.
	sales_order = frappe.qb.DocType("Sales Order")
	# //// Neoffice — the website's orders only, as the list and the revenue figure are (WEB_ORDER_FILTERS).
	to_fulfil, oldest_open = get_permitted_orders_query(
		[Count("*"), Min(sales_order.transaction_date)],
		filters=[*WEB_ORDER_FILTERS, build_order_tab() == "to_ship"],
	).run()[0]

	published_now = frappe.db.count("Style Attribute Variant", {"is_published": 1})
	# Nothing records when an option went live, so creation stands in.
	# ponytail: creation date proxies the publish date, revisit if a publish log ever lands
	published_new = frappe.db.count(
		"Style Attribute Variant", {"is_published": 1, "creation": [">=", window_start]}
	)

	# //// Neoffice — the orders collected in store are not to ship: the figure says them beside.
	to_collect = get_permitted_orders_query(
		[Count("*")], filters=[*WEB_ORDER_FILTERS, build_order_tab() == "to_collect"]
	).run()[0][0]
	waiting = (
		_("Oldest waiting since {0}").format(write_short_day(oldest_open, today))
		if oldest_open
		else _("Nothing waiting")
	)

	# Both panels show five rows while both tiles count the whole store, so the totals travel with the
	# preview: get_inventory already returns the filtered total, and limit=0 counts in the same pass.
	running_low = get_inventory(availability="low", page_length=OVERVIEW_PANEL_LENGTH)
	unpublishable = get_unpublishable_options(limit=0)

	return {
		"currency": get_store_currency(),
		"window_days": OVERVIEW_WINDOW_DAYS,
		# //// Neoffice — each figure says it is the website's: a shop owner read them as the company's.
		"stats": [
			{
				"key": "revenue",
				"label": _("Website revenue"),  # //// Neoffice
				"value": flt(current_window.revenue),
				"format": "currency",
				"delta": percent_change(current_window.revenue, previous_window.revenue),
			},
			{
				"key": "orders",
				"label": _("Website orders"),  # //// Neoffice
				"value": cint(current_window.orders),
				"format": "number",
				"delta": percent_change(current_window.orders, previous_window.orders),
			},
			{
				"key": "to_fulfil",
				"label": _("Website orders to ship"),  # //// Neoffice
				"value": to_fulfil,
				"format": "number",
				"delta": None,
				# //// Neoffice — the day in the order of the reader's language; upstream wrote the English one in all.
				"note": f"{waiting} · {_('{0} to collect in store').format(to_collect)}"
				if to_collect
				else waiting,
			},
			{
				"key": "products_live",
				"label": _("Website products live"),  # //// Neoffice
				"value": published_now,
				"format": "number",
				"delta": percent_change(published_now, published_now - published_new),
			},
		],
		"recent_orders": get_orders(status=order_status, page_length=OVERVIEW_PANEL_LENGTH)["orders"],
		"running_low": running_low["rows"],
		"running_low_total": running_low["total"],
		"needs_attention": unpublishable[:OVERVIEW_PANEL_LENGTH],
		"needs_attention_total": len(unpublishable),
	}


# //// Neoffice — added
def write_short_day(day, today) -> str:
	"""24 nov. or Nov 24, with its year when it is not this one."""
	day = getdate(day)
	return format_skeleton("MMMd" if day.year == today.year else "yMMMd", day, locale=get_reader_locale())


def read_sales_window(from_date, to_date):
	"""Revenue and order count for one date window. Sums base_grand_total, not grand_total: only the
	company-currency figure is addable across orders."""
	sales_order = frappe.qb.DocType("Sales Order")
	rows = (
		get_permitted_orders_query(
			[Sum(sales_order.base_grand_total).as_("revenue"), Count(sales_order.name).as_("orders")]
		)
		.where(is_webshop_order(sales_order))
		.where(sales_order.transaction_date >= from_date)
		.where(sales_order.transaction_date <= to_date)
	).run(as_dict=True)

	return rows[0] if rows else frappe._dict({"revenue": 0, "orders": 0})


def percent_change(current, previous):
	"""Month-over-month change, or None when there is no baseline to compare against."""
	previous = flt(previous)
	if not previous:
		return None
	return flt((flt(current) - previous) / previous * 100, 1)


def get_reporting_currency_symbol(currency):
	# Intl carries no narrow symbol for AED or SAR in a Latin locale and falls back to the code, so the
	# symbol has to come from the site's own Currency record.
	return frappe.get_cached_value("Currency", currency, "symbol") if currency else None
