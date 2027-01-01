# //// Neoffice — added file (no upstream equivalent)
"""The stages of a pickup in the shop, and the orders with nothing to deliver."""

import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce
from frappe.utils.data import cint, cstr

from commera.catalog.option_rules import DEFAULT_SIZE_VALUE
from commera.commera_b2b.offline import ACCOUNT
from commera.orders import lifecycle as upstream
from commera.orders.digital import needs_shipping

# An order its buyer collects in store climbs the same ladder in its own words: nothing of it ships.
PICKUP_STEP_SEQUENCE = ("confirmation_pending", "to_fulfil", "delivery_note_drafted", "delivered")


# The size kept for a product that has none is no word for a buyer or a merchant: "One Size", in English, stood under each
# plain item of an order. The line says none; what reads the product by its size gets the kept one back.
def say_size(size: str | None) -> str | None:
	return None if size == DEFAULT_SIZE_VALUE else size


def name_as_sold(item_codes) -> dict[str, str]:
	"""« Linen apron » by item code, where the ERP names the size a buyer took « Linen apron-M-SAG ». An item that is no size of
	another keeps its own name, and is left out."""
	item, model = frappe.qb.DocType("Item"), frappe.qb.DocType("Item").as_("model")
	codes = [code for code in set(item_codes) if code]
	if not codes:
		return {}
	query = frappe.qb.from_(item).join(model).on(model.name == item.variant_of)
	rows = query.select(item.name, model.item_name).where(item.name.isin(codes)).run()
	return {code: name for code, name in rows if name}


def get_kept_size(line) -> str:
	return line.size or DEFAULT_SIZE_VALUE


def get_drafted_orders():
	"""The orders with goods set aside on a draft note, as a subquery. A pickup is ready when such a note exists and nothing of the
	order is left off its notes, drafts included (get_unshipped_orders)."""
	line = frappe.qb.DocType("Delivery Note Item")
	return (
		frappe.qb.from_(line)
		.select(line.against_sales_order)
		.where((line.docstatus == 0) & (line.qty > 0) & line.against_sales_order.notnull())
	)


def is_ready_for_pickup(sales_order):
	"""The same thing as a condition on the list's query, the twin of pick_pickup_stage."""
	return (
		(sales_order.docstatus == 1)
		& sales_order.name.isin(get_drafted_orders())
		& sales_order.name.notin(upstream.get_unshipped_orders(get_drafted_orders(), drafts_count=True))
	)


def is_pickup(order) -> bool:
	"""Its buyer collects it in store: nothing ships, and its steps have their own words (orders/neo_pickup.py)."""
	return bool(cint(order.get("custom_is_store_pickup")))


def refuse_pickup(order):
	"""A screen left open, or several orders ticked at once, still ask to ship an order its buyer collects."""
	if is_pickup(order):
		frappe.throw(_("This order is collected in store: mark it ready, then hand it over."))


def name_pickup_stage(key: str) -> str:
	"""The stages of an order collected in store; those it shares with a delivery keep their words."""
	words = {
		"delivered": _("Collected", context="Store pickup"),
		"partly_fulfilled": _("Partly collected", context="Store pickup"),
		"delivery_note_drafted": _("Ready for pickup", context="Store pickup"),
		"to_fulfil": _("To prepare", context="Store pickup"),
	}
	return words.get(key) or (_(upstream.STAGE_LABELS[key]) if key in upstream.STAGE_LABELS else "")


def describe_pickup_state(order, lifecycle, payment_state: dict | None) -> dict:
	"""`since`: the moment it was ready, so the list says how long it has been waiting."""
	key = pick_pickup_stage(order, lifecycle)
	if key == "to_fulfil" and is_pending(payment_state) and not leaves_unpaid(order):
		return {"key": "awaiting_payment", "label": _("Awaiting payment"), "pickup": True}
	state = {"key": key, "label": name_pickup_stage(key) or cstr(order.status), "pickup": True}
	if key == "delivery_note_drafted":
		state["since"] = cstr(lifecycle.get("ready_on") or "")
	return state


def pick_pickup_stage(order, lifecycle) -> str:
	"""Ready once all that is left of the order is set aside; handed over is delivered, whoever submitted the note."""
	stage = upstream.pick_stage(order, lifecycle)
	if stage in ("fulfilled", "shipped"):
		return "delivered"
	if stage in ("partly_fulfilled", "packed", "delivery_note_drafted"):
		if lifecycle.get("has_draft_delivery_note") and not lifecycle.get("unprepared"):
			return "delivery_note_drafted"
		return stage if stage == "partly_fulfilled" else "to_fulfil"
	return stage


def describe_pickup_progress(order, lifecycle) -> list:
	"""Confirmed, ready, collected: describe_progress for an order collected in store."""
	stage = pick_pickup_stage(order, lifecycle)
	timestamps = {
		**upstream.read_step_timestamps(order, lifecycle),
		"delivery_note_drafted": lifecycle.get("ready_on"),
	}
	timestamps["delivered"] = timestamps["delivered"] or timestamps["shipped"]
	current = {"partly_fulfilled": "delivery_note_drafted", "partially_returned": "delivered"}.get(
		stage, stage
	)
	if current in upstream.TERMINAL_STAGES or current not in PICKUP_STEP_SEQUENCE:
		reached = 1 if cint(order.docstatus) else 0
		if lifecycle.get("delivery_notes"):
			reached = 3
		elif lifecycle.get("has_draft_delivery_note"):
			reached = 2
	else:
		reached = PICKUP_STEP_SEQUENCE.index(current)
	ended = stage in upstream.TERMINAL_STAGES
	steps = []
	for index, key in enumerate(PICKUP_STEP_SEQUENCE):
		if ended and index > reached:
			break
		state = "done" if ended or index < reached else "current" if index == reached else "upcoming"
		step = upstream.build_step(key, state, timestamps, upstream.STEP_LABELS)
		if key == "delivery_note_drafted":
			step["label"] = _("Ready", context="Store pickup")
		elif key == "delivered":
			step["label"] = _("Collected", context="Store pickup")
		steps.append(step)
	if ended:
		steps.append(upstream.build_step(stage, "current", timestamps, upstream.STEP_LABELS))
	elif stage in ("partly_fulfilled", "partially_returned"):
		steps[reached]["note"] = name_pickup_stage(stage)
	return steps


def owes_no_delivery(order) -> bool:
	"""Gift cards, a course (shipping/not_shipped.py), a service: the ERP itself waits for no delivery note."""
	return bool(cint(order.get("skip_delivery_note")))


def is_pending(payment_state: dict | None) -> bool:
	return (payment_state or {}).get("key") == "pending"


def leaves_unpaid(order) -> bool:
	"""On account, the goods leave first and the invoice is paid later: the order is to ship, or to prepare, at once. What no
	parcel carries (a gift card, a course) waits for the money all the same."""
	on_account = order.get("custom_ecommerce_payment_mode") == ACCOUNT
	return on_account and not owes_no_delivery(order) and needs_shipping(order)


def is_sent_unpaid(sales_order):
	"""The same thing as a condition on the list's query, the twin of leaves_unpaid. An order the merchant holds back is not to
	ship: it stays with the unpaid ones."""
	return (
		(Coalesce(sales_order.custom_ecommerce_payment_mode, "") == ACCOUNT)
		& (sales_order.status != "On Hold")
		& (Coalesce(sales_order.skip_delivery_note, 0) == 0)
		& (Coalesce(sales_order.commera_digital_only, 0) == 0)
	)


def describe_own_state(order, key: str, payment_state: dict | None) -> dict | None:
	"""Before upstream's « Awaiting payment »: an order on account is to ship, unpaid as it is. And the words of an order with
	nothing to deliver, where upstream's speak of a shipment. « Delivered » says it is billed, no more: its cards are sent once it
	is paid in full."""
	if key == "to_fulfil" and is_pending(payment_state):
		return (
			{"key": key, "label": _(upstream.get_stage_labels(order)[key])} if leaves_unpaid(order) else None
		)
	if not owes_no_delivery(order):
		return None
	if key == "delivered":
		if (payment_state or {}).get("key") in ("pending", "partially_paid"):
			return {"key": "awaiting_payment", "label": _("Awaiting payment")}
		return {"key": key, "label": _("Completed", context="Order")}  # nothing was carried to anyone
	# its money came in apart from an invoice
	return {"key": key, "label": _("To bill")} if key == "to_fulfil" else None


def refuse_without_delivery(order):
	"""A screen left open, or several orders ticked at once, still ask to ship it."""
	if owes_no_delivery(order):
		frappe.throw(_("Nothing to ship"))
