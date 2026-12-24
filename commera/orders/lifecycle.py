# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe import N_, _
from frappe.query_builder import Case
from frappe.query_builder.functions import Coalesce, Max, Min, Sum
from frappe.utils.data import cint, cstr, flt, get_datetime, getdate

from commera.commera_loyalty.orders import get_card_fields, get_deduction_fields  # //// Neoffice
from commera.product_options import DEFAULT_OPTION_VALUE
from commera.refunds import is_cancelled  # //// Neoffice
from commera.utils import get_item_images

PAGE_LENGTH = 20

# Caps the IN lists the batched lifecycle reads build from a page.
MAX_PAGE_LENGTH = 100

OPEN_STATUSES = ("To Deliver and Bill", "To Deliver", "To Bill")

ORDER_FIELDS = (
	"name",
	"customer",
	"customer_name",
	"contact_email",
	"contact_phone",
	"contact_mobile",
	"transaction_date",
	"creation",
	"order_type",
	"status",
	"docstatus",
	"currency",
	"conversion_rate",
	"total",
	"net_total",
	"discount_amount",
	"total_taxes_and_charges",
	"grand_total",
	"rounded_total",
	"disable_rounded_total",
	"rounding_adjustment",
	"base_grand_total",
	"base_rounded_total",
	"shipping_rule",
	"per_delivered",
	"skip_delivery_note",  # //// Neoffice — see owes_no_delivery
	"total_qty",
	"custom_ecommerce_payment_mode",
	"custom_ecommerce_status",
	"custom_delivery_option",
	"custom_discount_allocations",
	"custom_cart_attributes",
	"shipping_address",
	"shipping_address_name",
	"customer_address",
	"address_display",
	"company",
	"company_address",
	"po_no",
	"commera_b2b_quote",
	"modified",
	# //// Neoffice — collected in store: see is_pickup and orders/pickup.py
	"custom_is_store_pickup",
	"custom_store",
	"commera_pickup_person",
	"commera_pickup_phone",
)

# Priority order, read top-down: an order is described by the furthest rung it has reached.
STAGE_LABELS = {
	"cancelled": N_("Cancelled"),
	"returned": N_("Returned"),
	"partially_returned": N_("Partially returned"),
	"delivered": N_("Delivered"),
	"shipped": N_("Shipped"),
	# Everything went out but no carrier reports on it: to the owner that is still "Shipped".
	"fulfilled": N_("Shipped"),
	"partly_fulfilled": N_("Partly shipped"),
	"packed": N_("Packed"),
	"delivery_note_drafted": N_("Packing"),
	"to_fulfil": N_("To ship"),
	# An unsubmitted order is waiting on the owner, which is what "Draft" failed to tell them.
	"confirmation_pending": N_("Confirmation pending"),
}

# Sequential timeline, unlike STAGE_LABELS above, which is a priority ordering.
STEP_SEQUENCE = (
	"confirmation_pending",
	"to_fulfil",
	"delivery_note_drafted",
	"packed",
	"shipped",
	"delivered",
)
STEP_POSITIONS = {key: index for index, key in enumerate(STEP_SEQUENCE)}

# Milestone wording, not badge wording; same keys as STAGE_LABELS.
# Shop owners don't know what a Delivery Note is, so the wording stays plain even where the key isn't.
STEP_LABELS = {
	"confirmation_pending": N_("To confirm"),
	"to_fulfil": N_("Confirmed"),
	"delivery_note_drafted": N_("Packing"),
	"packed": N_("Packed"),
	"shipped": N_("Shipped"),
	"delivered": N_("Delivered"),
	"cancelled": N_("Cancelled"),
	"returned": N_("Returned"),
}

# A passed node names what happened, not what the order was waiting for.
DONE_STEP_LABELS = {"confirmation_pending": N_("Placed")}

# Rungs that annotate the dispatch node instead of earning a node of their own.
QUANTITY_STAGES = {"partly_fulfilled": "shipped", "fulfilled": "shipped"}

# These END the path rather than sitting on it.
TERMINAL_STAGES = ("cancelled", "returned")

# Anything unlisted (Draft, Ready To Ship, Cancelled) has not physically moved.
SHIPMENT_STAGES = {
	"Delivered": "delivered",
	"RTO": "returned",
	"Pickup Scheduled": "shipped",
	"In Transit": "shipped",
	"Out For Delivery": "shipped",
	"Undelivered": "shipped",
	"Lost": "shipped",
}

# //// Neoffice — an order its buyer collects in store climbs the same ladder in its own words: nothing of it ships.
PICKUP_STEP_SEQUENCE = ("confirmation_pending", "to_fulfil", "delivery_note_drafted", "delivered")

# Rungs where the order no longer waits on the owner; `shipped` is here deliberately.
SETTLED_STAGES = frozenset({"cancelled", "returned", "partially_returned", "delivered", "shipped"})


def get_returned_orders():
	line = frappe.qb.DocType("Delivery Note Item")
	return (
		frappe.qb.from_(line)
		.select(line.against_sales_order)
		.where((line.docstatus == 1) & (line.qty < 0) & line.against_sales_order.notnull())
	)


def get_unshipped_orders(names=None, *, drafts_count: bool = False):  # //// Neoffice — `drafts_count`
	"""Count gross dispatches per order line. Replacements cannot cover a different unshipped line."""
	item = frappe.qb.DocType("Sales Order Item")
	line = frappe.qb.DocType("Delivery Note Item")
	counted = (
		line.docstatus < 2 if drafts_count else line.docstatus == 1
	)  # //// Neoffice — see get_drafted_orders
	return (
		frappe.qb.from_(item)
		.left_join(line)
		.on((line.so_detail == item.name) & counted & (line.qty > 0))  # //// Neoffice — `counted`
		.select(item.parent)
		.where((item.delivered_by_supplier == 0) & item.parent.isin(names or get_returned_orders()))
		.groupby(item.parent, item.name, item.qty)
		.having(Coalesce(Sum(line.qty), 0) < item.qty)
	)


def get_drafted_orders():
	"""//// Neoffice — the orders with goods set aside on a draft note, as a subquery. A pickup is ready when such a note exists and nothing of the
	order is left off its notes, drafts included (get_unshipped_orders)."""
	line = frappe.qb.DocType("Delivery Note Item")
	return (
		frappe.qb.from_(line)
		.select(line.against_sales_order)
		.where((line.docstatus == 0) & (line.qty > 0) & line.against_sales_order.notnull())
	)


def is_ready_for_pickup(sales_order):
	"""//// Neoffice — the same thing as a condition on the list's query, the twin of pick_pickup_stage."""
	return (
		(sales_order.docstatus == 1)
		& sales_order.name.isin(get_drafted_orders())
		& sales_order.name.notin(get_unshipped_orders(get_drafted_orders(), drafts_count=True))
	)


def get_in_transit_orders(names=None):
	"""A submitted return can coexist with another parcel still in transit."""
	line = frappe.qb.DocType("Delivery Note Item")
	note = frappe.qb.DocType("Delivery Note")
	link = frappe.qb.DocType("Shipment Delivery Note")
	shipment = frappe.qb.DocType("Shipment")
	latest = Max(shipment.creation)
	delivered = Max(
		Case().when(shipment.custom_shipment_status.isin(["Delivered", "RTO"]), shipment.creation)
	)
	return (
		frappe.qb.from_(line)
		.join(note)
		.on(note.name == line.parent)
		.left_join(link)
		.on((link.delivery_note == note.name) & (link.docstatus < 2))
		.left_join(shipment)
		.on(
			(shipment.name == link.parent)
			& (shipment.docstatus < 2)
			& (shipment.custom_shipment_status != "Cancelled")
		)
		.select(line.against_sales_order)
		.where(line.against_sales_order.isin(names or get_returned_orders()))
		.where(
			(note.docstatus == 1)
			& (note.is_return == 0)
			& (Coalesce(note.custom_fulfilment_status, "") != "Delivered")
		)
		.groupby(line.against_sales_order, note.name, note.custom_fulfilment_status)
		.having(
			((latest.isnull()) & (note.custom_fulfilment_status == "Fulfilled"))
			| (latest.notnull() & (delivered.isnull() | (latest > delivered)))
		)
	)


def get_manually_delivered_orders():
	line = frappe.qb.DocType("Delivery Note Item")
	note = frappe.qb.DocType("Delivery Note")
	return (
		frappe.qb.from_(line)
		.join(note)
		.on(note.name == line.parent)
		.select(line.against_sales_order)
		.where((note.docstatus == 1) & (note.is_return == 0))
		.groupby(line.against_sales_order)
		.having(Min(Case().when(note.custom_fulfilment_status == "Delivered", 1).else_(0)) == 1)
	)


def get_orders_by_latest_shipment(stage: str):
	"""The orders whose newest shipment puts them on `stage`, as a subquery. Only the latest counts: a
	rebooked order carries a stale older request that must not decide its stage."""
	shipment = frappe.qb.DocType("Shipment")
	statuses = tuple(status for status, status_stage in SHIPMENT_STAGES.items() if status_stage == stage)
	newest_match = Max(
		Case().when(shipment.custom_shipment_status.isin(statuses), shipment.creation).else_(None)
	)
	return (
		frappe.qb.from_(shipment)
		.select(shipment.custom_sales_order)
		.where(shipment.docstatus < 2)
		.where(shipment.custom_sales_order.notnull())
		.groupby(shipment.custom_sales_order)
		.having(newest_match == Max(shipment.creation))
	)


def describe_state(order, lifecycle=None, payment_state: dict | None = None):
	"""Where this order sits on the fulfilment ladder: a stable key plus the owner-facing label. Pass
	`payment_state` to word an unpaid order as build_order_tab files it."""
	lifecycle = lifecycle or frappe._dict()
	if is_pickup(order):  # //// Neoffice
		return describe_pickup_state(order, lifecycle, payment_state)
	key = pick_stage(order, lifecycle)
	sent = key == "delivered" and owes_no_delivery(order)  # //// Neoffice
	# A confirmed order still waiting for its money sits in the Unpaid tab, so it is not "To ship".
	payment = (payment_state or {}).get("key")
	# //// Neoffice — cards are sent once paid in full: `sent` says the order is billed, no more
	if (payment == "pending" and key == "to_fulfil") or (sent and payment in ("pending", "partially_paid")):
		return {"key": "awaiting_payment", "label": _("On hold")}
	if sent:  # //// Neoffice — nothing was carried to anyone
		return {"key": key, "label": _("Completed", context="Order")}
	if key == "to_fulfil" and owes_no_delivery(
		order
	):  # //// Neoffice — its money came in apart from an invoice
		return {"key": key, "label": _("To bill")}
	label = STAGE_LABELS.get(key)
	return {"key": key, "label": _(label or cstr(order.status))}  # //// Neoffice — "On Hold" too


def is_pickup(order) -> bool:
	"""//// Neoffice — its buyer collects it in store: nothing ships, and its steps have their own words (orders/pickup.py)."""
	return bool(cint(order.get("custom_is_store_pickup")))


def refuse_pickup(order):
	"""//// Neoffice — a screen left open, or several orders ticked at once, still ask to ship an order its buyer collects."""
	if is_pickup(order):
		frappe.throw(_("This order is collected in store: mark it ready, then hand it over."))


def name_pickup_stage(key: str) -> str:
	"""//// Neoffice — the stages of an order collected in store; those it shares with a delivery keep their words."""
	words = {
		"delivered": _("Collected", context="Store pickup"),
		"partly_fulfilled": _("Partly collected", context="Store pickup"),
		"delivery_note_drafted": _("Ready for pickup", context="Store pickup"),
		"to_fulfil": _("To prepare", context="Store pickup"),
	}
	return words.get(key) or (_(STAGE_LABELS[key]) if key in STAGE_LABELS else "")


def describe_pickup_state(order, lifecycle, payment_state: dict | None) -> dict:
	"""//// Neoffice — `since`: the moment it was ready, so the list says how long it has been waiting."""
	key = pick_pickup_stage(order, lifecycle)
	if key == "to_fulfil" and (payment_state or {}).get("key") == "pending":
		return {"key": "awaiting_payment", "label": _("On hold"), "pickup": True}
	state = {"key": key, "label": name_pickup_stage(key) or cstr(order.status), "pickup": True}
	if key == "delivery_note_drafted":
		state["since"] = cstr(lifecycle.get("ready_on") or "")
	return state


def pick_pickup_stage(order, lifecycle) -> str:
	"""//// Neoffice — ready once all that is left of the order is set aside; handed over is delivered, whoever submitted the note."""
	stage = pick_stage(order, lifecycle)
	if stage in ("fulfilled", "shipped"):
		return "delivered"
	if stage in ("partly_fulfilled", "packed", "delivery_note_drafted"):
		if lifecycle.get("has_draft_delivery_note") and not lifecycle.get("unprepared"):
			return "delivery_note_drafted"
		return stage if stage == "partly_fulfilled" else "to_fulfil"
	return stage


def describe_pickup_progress(order, lifecycle) -> list:
	"""//// Neoffice — confirmed, ready, collected: describe_progress for an order collected in store."""
	stage = pick_pickup_stage(order, lifecycle)
	timestamps = {
		**read_step_timestamps(order, lifecycle),
		"delivery_note_drafted": lifecycle.get("ready_on"),
	}
	timestamps["delivered"] = timestamps["delivered"] or timestamps["shipped"]
	current = {"partly_fulfilled": "delivery_note_drafted", "partially_returned": "delivered"}.get(
		stage, stage
	)
	if current in TERMINAL_STAGES or current not in PICKUP_STEP_SEQUENCE:
		reached = 1 if cint(order.docstatus) else 0
		if lifecycle.get("delivery_notes"):
			reached = 3
		elif lifecycle.get("has_draft_delivery_note"):
			reached = 2
	else:
		reached = PICKUP_STEP_SEQUENCE.index(current)
	ended = stage in TERMINAL_STAGES
	steps = []
	for index, key in enumerate(PICKUP_STEP_SEQUENCE):
		if ended and index > reached:
			break
		state = "done" if ended or index < reached else "current" if index == reached else "upcoming"
		step = build_step(key, state, timestamps)
		if key == "delivery_note_drafted":
			step["label"] = _("Ready", context="Store pickup")
		elif key == "delivered":
			step["label"] = _("Collected", context="Store pickup")
		steps.append(step)
	if ended:
		steps.append(build_step(stage, "current", timestamps))
	elif stage in ("partly_fulfilled", "partially_returned"):
		steps[reached]["note"] = name_pickup_stage(stage)
	return steps


def owes_no_delivery(order) -> bool:
	"""//// Neoffice — gift cards alone travel by email: the ERP itself waits for no delivery note."""
	return bool(cint(order.get("skip_delivery_note")))


def refuse_without_delivery(order):
	"""//// Neoffice — a screen left open, or several orders ticked at once, still ask to ship it."""
	if owes_no_delivery(order):
		frappe.throw(_("Nothing to ship"))


def pick_stage(order, lifecycle) -> str:
	"""The furthest rung this order has reached, tried from the top of the ladder down."""
	if is_cancelled(order):  # //// Neoffice — cancelled by a credit note too (it stays submitted)
		return "cancelled"
	if lifecycle.get("has_return") and lifecycle.get("returned_qty"):
		if lifecycle.get("unshipped") and order.status != "Closed":
			return "partly_fulfilled"
		if lifecycle.get("in_transit"):
			return "shipped"
		if lifecycle.get("returned_qty", 0) < flt(order.get("total_qty")):
			return "partially_returned"
		return "returned"
	stage_from_shipment = lifecycle.get("stage_from_shipment")
	if stage_from_shipment == "returned" or (stage_from_shipment and not is_part_shipped(order)):
		return stage_from_shipment
	if lifecycle.get("has_return"):
		return "returned"
	if order.status == "Completed" and owes_no_delivery(order):  # //// Neoffice
		return "delivered"
	if order.status == "Completed" or flt(order.per_delivered) >= 100:
		if lifecycle.get("all_packages_delivered"):
			return "delivered"
		return "fulfilled"
	if flt(order.per_delivered) > 0:
		return "partly_fulfilled"
	# Below fulfilment: ERPNext refuses a Packing Slip against anything but a draft Delivery Note.
	if lifecycle.get("has_packing_slip"):
		return "packed"
	if lifecycle.get("has_draft_delivery_note"):
		return "delivery_note_drafted"
	if cint(order.docstatus) == 0:
		return "confirmation_pending"
	if order.status in OPEN_STATUSES:
		return "to_fulfil"
	# On Hold, Closed and friends keep ERPNext's own word rather than a rung they never reached.
	return cstr(order.status)


def is_part_shipped(order) -> bool:
	# A parcel carries only the units on its Delivery Note; closing the order is what settles the rest.
	return 0 < flt(order.per_delivered) < 100 and order.status != "Closed"


def describe_progress(order, lifecycle=None, state: str | None = None) -> list:  # //// Neoffice — `state`
	"""The order's walk along the fulfilment path, as the nodes a stepper draws."""
	lifecycle = lifecycle or frappe._dict()
	if is_pickup(order):  # //// Neoffice
		return describe_pickup_progress(order, lifecycle)
	stage = pick_stage(order, lifecycle)
	if (
		state == "awaiting_payment" and stage == "delivered"
	):  # //// Neoffice — billed, its cards wait for the money
		stage = "to_fulfil"
	timestamps = read_step_timestamps(order, lifecycle)
	reached = furthest_step_reached(order, lifecycle)

	sequence = get_step_sequence(lifecycle)
	if owes_no_delivery(order):  # //// Neoffice — nothing is packed nor carried: the walk is short
		sequence = ("confirmation_pending", "to_fulfil", "delivered")

	if stage in TERMINAL_STAGES:
		steps = [build_step(key, "done", timestamps) for key in sequence if STEP_POSITIONS[key] <= reached]
		steps.append(build_step(stage, "current", timestamps))
		return steps

	# A stage with no node of its own borrows the dispatch node, or falls back to the paperwork.
	current = STEP_POSITIONS.get(QUANTITY_STAGES.get(stage, stage), reached)
	has_own_words = stage not in STEP_POSITIONS and stage != "fulfilled"
	note = (STAGE_LABELS.get(stage) or cstr(order.status)) if has_own_words else None

	steps = [  # //// Neoffice — named, for the last word below
		build_step(
			key,
			get_step_state(STEP_POSITIONS[key], current),
			timestamps,
			note=note if STEP_POSITIONS[key] == current else None,
		)
		for key in sequence
	]
	if owes_no_delivery(order):  # //// Neoffice
		steps[-1]["label"] = _("Completed", context="Order")
	return steps


def get_step_sequence(lifecycle) -> tuple:
	"""Packing is optional paperwork: without a Packing Slip nothing proves it happened, so the ladder
	does not draw a Packed node that would read as done with no date."""
	if lifecycle.get("has_packing_slip"):
		return STEP_SEQUENCE
	return tuple(key for key in STEP_SEQUENCE if key != "packed")


def get_step_state(position: int, current: int) -> str:
	if position < current:
		return "done"
	return "current" if position == current else "upcoming"


def build_step(key: str, state: str, timestamps: dict, note: str | None = None) -> dict:
	"""One node. `at` is only ever a date a document actually carries, never an inferred one."""
	label = DONE_STEP_LABELS.get(key, STEP_LABELS[key]) if state == "done" else STEP_LABELS[key]
	return {
		"key": key,
		"label": _(label),
		"state": state,
		"at": timestamps.get(key),
		"note": _(note) if note else None,
	}


def furthest_step_reached(order, lifecycle) -> int:
	"""How far along the sequence the paperwork proves this order got."""
	# A submitted order has cleared confirmation, so its walk starts a rung above a draft's.
	reached = 0 if cint(order.docstatus) == 0 else STEP_POSITIONS["to_fulfil"]
	if lifecycle.get("has_draft_delivery_note") or lifecycle.get("delivery_notes"):
		reached = STEP_POSITIONS["delivery_note_drafted"]
	if lifecycle.get("has_packing_slip"):
		reached = max(reached, STEP_POSITIONS["packed"])
	# A return proves the goods went out before they came back, and it is what reset per_delivered.
	if flt(order.per_delivered) > 0 or lifecycle.get("has_return") or lifecycle.get("dispatched_on"):
		reached = max(reached, STEP_POSITIONS["shipped"])
	if lifecycle.get("stage_from_shipment") in ("shipped", "delivered", "returned"):
		reached = max(reached, STEP_POSITIONS["shipped"])
	# RTO is a parcel that came back without ever arriving, so only an actual delivery scan counts.
	if lifecycle.get("stage_from_shipment") == "delivered" or lifecycle.get("all_packages_delivered"):
		reached = max(reached, STEP_POSITIONS["delivered"])
	return reached


def read_step_timestamps(order, lifecycle) -> dict:
	"""When each node happened, from the documents the lifecycle reader already fetched."""
	return {
		"confirmation_pending": order.get("creation"),
		# A draft carries an order date already, but nothing has been confirmed on it yet.
		"to_fulfil": get_event_time(order.transaction_date, order.get("creation"))
		if cint(order.docstatus)
		else None,
		"delivery_note_drafted": lifecycle.get("drafted_on"),
		"packed": lifecycle.get("packed_on"),
		"shipped": lifecycle.get("shipped_on") or lifecycle.get("dispatched_on"),
		"delivered": lifecycle.get("delivered_on"),
		# An RTO has no return document, so the carrier's word is the fallback, not the first choice.
		"returned": lifecycle.get("returned_on") or lifecycle.get("carrier_returned_on"),
		# Cancelling is the last thing that can be done to a Sales Order.
		# ponytail: modified stands in for a cancellation timestamp, revisit if a version log is read here
		"cancelled": order.get("modified") if is_cancelled(order) else None,  # //// Neoffice — see pick_stage
	}


def get_event_time(at, created):
	"""A document's own date, never before the moment it was recorded that same day: otherwise a
	shipment posted at 10:00:00 sorts before the 10:00:01 draft it was made from."""
	if not at or not created:
		return at
	at, created = get_datetime(at), get_datetime(created)
	return max(at, created) if getdate(at) == getdate(created) else at


def keep_earliest(lifecycle, field: str, value) -> None:
	"""First of its kind wins: an order split across two delivery notes was drafted when the first
	one was, not when the last one was."""
	if not value:
		return
	current = lifecycle.get(field)
	if current is None or value < current:
		lifecycle[field] = value


def keep_latest(lifecycle, field: str, value) -> None:
	"""Last of its kind wins: an order returned in two parts came back when the last part did."""
	if not value:
		return
	current = lifecycle.get(field)
	if current is None or value > current:
		lifecycle[field] = value


def new_lifecycle():
	"""An order's blank lifecycle, so every reader can append to the lists without a guard."""
	return frappe._dict(delivery_notes=[], printable_delivery_notes=[])


def read_order_lifecycles(order_names: list) -> dict:
	"""Fulfilment paperwork behind a page of orders, keyed by `cstr(name)` - an autoincrement name is an int.
	`delivery_notes` is submitted notes; `printable_delivery_notes` adds drafts but never returns."""
	if not order_names:
		return {}

	lifecycles = {cstr(name): new_lifecycle() for name in order_names}

	delivery_note_links = frappe.get_all(
		"Delivery Note Item",
		filters={"against_sales_order": ["in", order_names], "docstatus": ["<", 2]},
		fields=["parent", "against_sales_order", "qty", "docstatus"],
	)
	orders_by_delivery_note = {}
	for row in delivery_note_links:
		if row.docstatus == 1 and row.qty < 0:
			lifecycle = lifecycles[cstr(row.against_sales_order)]
			lifecycle.returned_qty = flt(lifecycle.returned_qty) - flt(row.qty)
		orders_by_delivery_note.setdefault(cstr(row.parent), set()).add(cstr(row.against_sales_order))

	delivery_note_names = list(orders_by_delivery_note)
	if delivery_note_names:
		package_statuses_by_order: dict[str, list[str]] = {}
		for note in frappe.get_all(
			"Delivery Note",
			filters={"name": ["in", delivery_note_names]},
			fields=[
				"name",
				"docstatus",
				"is_return",
				"creation",
				"posting_date",
				"posting_time",
				"custom_fulfilment_status",
				"custom_delivered_at",
			],
		):
			# With its time, so the activity can tell a shipment from the preparing done that morning.
			posted_at = get_event_time(
				f"{note.posting_date} {note.posting_time or '00:00:00'}", note.creation
			)
			for order_name in orders_by_delivery_note.get(cstr(note.name), ()):
				lifecycle = lifecycles.setdefault(order_name, new_lifecycle())
				if cint(note.is_return) and not cint(note.docstatus):
					continue
				if not cint(note.is_return):
					lifecycle.printable_delivery_notes.append(cstr(note.name))
				if cint(note.docstatus) == 1:
					lifecycle.delivery_notes.append(cstr(note.name))
					if cint(note.is_return):
						lifecycle.has_return = True
						keep_latest(lifecycle, "returned_on", posted_at)
						continue
					keep_earliest(lifecycle, "dispatched_on", posted_at)
					package_statuses_by_order.setdefault(order_name, []).append(
						cstr(note.custom_fulfilment_status)
					)
					if cstr(note.custom_fulfilment_status) == "Delivered" and note.custom_delivered_at:
						keep_latest(lifecycle, "delivered_on", note.custom_delivered_at)
				else:
					lifecycle.has_draft_delivery_note = True
					keep_latest(
						lifecycle, "ready_on", note.creation
					)  # //// Neoffice — see describe_pickup_state
				# A return note never dates the drafting of the outbound one.
				keep_earliest(lifecycle, "drafted_on", note.creation)

		for order_name, statuses in package_statuses_by_order.items():
			if statuses and all(status == "Delivered" for status in statuses):
				lifecycles[order_name].all_packages_delivered = True

		for slip in frappe.get_all(
			"Packing Slip",
			filters={"delivery_note": ["in", delivery_note_names], "docstatus": ["<", 2]},
			fields=["delivery_note", "creation"],
		):
			for order_name in orders_by_delivery_note.get(cstr(slip.delivery_note), ()):
				lifecycles[order_name].has_packing_slip = True
				keep_earliest(lifecycles[order_name], "packed_on", slip.creation)

	# //// Neoffice — what is left off every note, drafts included: a pickup is ready when nothing is.
	if drafted := [name for name, state in lifecycles.items() if state.has_draft_delivery_note]:
		for name in get_unshipped_orders(drafted, drafts_count=True).run(pluck=True):
			lifecycles[cstr(name)].unprepared = True

	returned = [name for name, state in lifecycles.items() if state.has_return]
	if returned:
		for name in get_unshipped_orders(returned).run(pluck=True):
			lifecycles[cstr(name)].unshipped = True
		for name in get_in_transit_orders(returned).run(pluck=True):
			lifecycles[cstr(name)].in_transit = True

	read_shipment_stages(order_names, lifecycles)

	for lifecycle in lifecycles.values():
		lifecycle.delivery_notes = sorted(set(lifecycle.delivery_notes))
		lifecycle.printable_delivery_notes = sorted(set(lifecycle.printable_delivery_notes))
	return lifecycles


def read_shipment_stages(order_names: list, lifecycles: dict) -> None:
	"""Fold each order's latest carrier status into its lifecycle, in one read."""
	for shipment in frappe.get_all(
		"Shipment",
		filters={"custom_sales_order": ["in", order_names], "docstatus": ["<", 2]},
		fields=["custom_sales_order", "custom_shipment_status", "creation", "modified", "pickup_date"],
		order_by="creation desc",
	):
		lifecycle = lifecycles.get(cstr(shipment.custom_sales_order))
		if lifecycle is None or "stage_from_shipment" in lifecycle:
			continue
		stage = SHIPMENT_STAGES.get(cstr(shipment.custom_shipment_status))
		lifecycle.stage_from_shipment = stage
		if stage in ("shipped", "delivered", "returned"):
			# The carrier's pickup date wins over the booking date where the provider gave one.
			keep_earliest(lifecycle, "shipped_on", shipment.pickup_date or shipment.creation)
		if stage in ("delivered", "returned"):
			field = "delivered_on" if stage == "delivered" else "carrier_returned_on"
			keep_latest(lifecycle, field, shipment.modified)


def read_order(sales_order: str | int) -> frappe._dict:
	order = read_orders([sales_order]).get(cstr(sales_order))
	if not order:
		frappe.throw(_("Order {0} not found").format(sales_order), frappe.DoesNotExistError)
	return order


def read_orders(order_names: list, extra_fields: list | tuple = (), *, include_tags: bool = True) -> dict:
	"""Orders keyed by `cstr(name)` with their `lines`, `lifecycle` and `tags`, in the same number of
	queries however many there are. No permission check: every caller makes its own."""
	if not order_names:
		return {}

	# //// Neoffice — what the points and a gift card did is read with the order: no query of its own (commera_loyalty)
	extra_fields = [*extra_fields, *get_card_fields(), *get_deduction_fields()]
	orders = {
		cstr(order.name): order
		for order in frappe.get_all(
			"Sales Order", filters={"name": ["in", order_names]}, fields=[*ORDER_FIELDS, *extra_fields]
		)
	}
	if not orders:
		return {}

	found_names = list(orders)
	lines_by_order = read_order_lines(found_names)
	lifecycles = read_order_lifecycles(found_names)
	tags_by_order = {}
	if include_tags:
		for row in frappe.get_all(
			"Tag Link",
			filters={"document_type": "Sales Order", "document_name": ["in", found_names]},
			fields=["document_name", "tag"],
		):
			tags_by_order.setdefault(cstr(row.document_name), []).append(row.tag)

	for name, order in orders.items():
		order.lines = lines_by_order.get(name, [])
		order.lifecycle = lifecycles.get(name, frappe._dict())
		order.tags = tags_by_order.get(name, [])
	return orders


def read_order_lines(order_names: list[str]) -> dict[str, list]:
	lines = frappe.get_all(
		"Sales Order Item",
		filters={"parent": ["in", order_names], "parenttype": "Sales Order"},
		fields=[
			"name",
			"parent",
			"idx",
			"item_code",
			"item_name",
			"qty",
			"delivered_qty",
			"delivered_by_supplier",
			"rate",
			"amount",
			"image",
			"custom_code_discount",
			"custom_line_attributes",
		],
		order_by="idx asc",
	)

	# The size lives on the variant's child row, not on the order line.
	sizes_by_item_code = {}
	variant_by_item_code = {}
	option_by_item_code = {}
	product_title_by_item_code = {}
	item_codes = list({row.item_code for row in lines if row.item_code})
	if item_codes:
		color_size_item = frappe.qb.DocType("Color Size Item")
		variant = frappe.qb.DocType("Style Attribute Variant")
		configurator = frappe.qb.DocType("Style Attribute Configurator")
		template = frappe.qb.DocType("Item").as_("template")
		for row in (
			frappe.qb.from_(color_size_item)
			.join(variant)
			.on(variant.name == color_size_item.parent)
			.left_join(configurator)
			.on(configurator.name == variant.configurator)
			.left_join(template)
			.on(template.name == configurator.item_template)
			.select(
				color_size_item.item_code,
				color_size_item.size,
				color_size_item.parent,
				variant.attribute_value,
				template.item_name.as_("product_title"),
			)
			.where(color_size_item.item_code.isin(item_codes))
			.where(color_size_item.parenttype == "Style Attribute Variant")
		).run(as_dict=True):
			sizes_by_item_code.setdefault(cstr(row.item_code), row.size)
			variant_by_item_code.setdefault(cstr(row.item_code), row.parent)
			product_title_by_item_code.setdefault(cstr(row.item_code), row.product_title)
			if row.attribute_value != DEFAULT_OPTION_VALUE:
				option_by_item_code.setdefault(cstr(row.item_code), row.attribute_value)

	missing_image_codes = list({row.item_code for row in lines if row.item_code and not row.image})
	image_by_item_code = get_item_images(missing_image_codes) if missing_image_codes else {}

	lines_by_order = {}
	for row in lines:
		row.size = sizes_by_item_code.get(cstr(row.item_code))
		row.option = option_by_item_code.get(cstr(row.item_code))
		row.product_title = product_title_by_item_code.get(cstr(row.item_code))
		row._variant_parent = variant_by_item_code.get(cstr(row.item_code))
		row.image = row.image or image_by_item_code.get(row.item_code)
		lines_by_order.setdefault(cstr(row.parent), []).append(row)
	return lines_by_order
