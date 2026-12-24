import re
from datetime import datetime

import frappe  # //// Neoffice — `quote` left with the support link (shop_contact.py)
from frappe import _, _lt
from frappe.utils.data import cint, cstr, flt, get_datetime, getdate, now_datetime

from commera.buy_again import get_lines_to_buy_again  # //// Neoffice
from commera.commera_b2b.offline import (  # //// Neoffice
	ACCOUNT,
	GIFT_CARD,
	PICKUP,
	TRANSFER,
	get_order_to_pay_url,
	is_offline,
)
from commera.commera_loyalty.card_page import add_order_card_looks  # //// Neoffice
from commera.commera_loyalty.orders import get_amount_paid_by_card  # //// Neoffice
from commera.commera_loyalty.sales import get_card_items  # //// Neoffice
from commera.commera_payment_gateways.shopper_payment import get_order_gateway_details
from commera.discounts.allocations import get_order_discount_rows
from commera.localization import (
	street,  # //// Neoffice — the address as its country writes it
)
from commera.localization import url as localized_url
from commera.localization.formatter import Formatter
from commera.order_access import (
	CUSTOMER_ACCESS,  # //// Neoffice
	OWNER_ACCESS,
	get_customer_order_condition,
	get_shopper_order_condition,
)
from commera.order_documents import get_order_documents  # //// Neoffice
from commera.orders.cancellation import can_cancel_order
from commera.orders.lifecycle import owes_no_delivery  # //// Neoffice
from commera.orders.packages import (
	get_delivered_at,
	get_undated_shipments,
	is_number_early,  # //// Neoffice
	read_order_packages,
	read_package_shipments,
	resolve_package_hold,
	resolve_package_status,
)
from commera.orders.payments import (
	describe_payment_method,
	describe_payment_state,
	read_credited_off,  # //// Neoffice
	read_orders_payments_batch,  # //// Neoffice — the day it was paid
	read_paid_orders,
)
from commera.orders.return_window import get_next_return_by, get_return_coverage
from commera.orders.returns import read_return_windows
from commera.orders.till import was_taken_at_the_counter  # //// Neoffice
from commera.sdk import account as shopper_account
from commera.sdk.orders import read_order_results
from commera.shipping.tracking import read_delivered_scans
from commera.shop_contact import get_contact, get_contact_link  # //// Neoffice
from commera.shop_themes import pickup_view  # //// Neoffice — an order collected in store

# //// Neoffice — the parcel's headline and steps, the order's PDFs, its returns: as the account's other pages
from commera.shop_themes.papers_view import (
	get_order_papers,
	get_parcel_headline,
	get_parcel_state,
	get_parcel_steps,
)
from commera.shop_themes.returns_view import (  # //// Neoffice — utils: see pickup_view
	build_return_cards,
	get_window_label,
)

# By what one date can say about the units left to return: see get_return_coverage.
RETURN_SUMMARIES = {
	"all": _lt("Returnable until {0}"),
	"some": _lt("Some items returnable until {0}"),
	"vary": _lt("First return window closes {0}"),
}
RETURN_HEADLINES = {
	"all": _lt("Eligible for return until {0}"),
	"some": _lt("Some items are eligible for return until {0}"),
	"vary": _lt("Return dates vary by package. The first is {0}"),
}

LIST_FILTERS = ("all", "attention", "active", "delivered", "closed")
MAX_FILTER_SCAN = 200

CARRIER_STATUS_LABELS = {
	"Out For Delivery": "Out for delivery",
	"In Transit": "In transit",
	"Picked Up": "Picked up",
	"Pickup Scheduled": "Pickup scheduled",
	"Ready To Ship": "Ready to ship",
	"Delivered": "Delivered",
	"Undelivered": "Delivery attempted",
	"RTO": "Returning to sender",
	"On Hold": "On hold",
}


def short_order_id(name: str | int) -> str:
	text = cstr(name)
	match = re.search(r"-(\d+)$", text)
	return f"#{match.group(1)}" if match else f"#{text}"


def normalize_carrier_status(raw: str | None) -> str:
	text = cstr(raw).strip()
	if not text:
		return ""
	return _(CARRIER_STATUS_LABELS.get(text, text))


def format_short_date(value) -> str:
	if not value:
		return ""
	return Formatter.current().date(value, "medium")


def format_return_label(windows: list[dict], labels: dict) -> str:
	coverage = get_return_coverage(windows)
	if not coverage:
		return ""
	return str(labels[coverage]).format(format_short_date(get_next_return_by(windows)))


def format_item_return_dates(item_code: str, windows: list[dict]) -> str:
	"""When each unit of one item must go back, as units in different packages can differ."""
	dates = [
		(window["items"][item_code], format_short_date(window["return_by"]))
		for window in windows
		if window["is_open"] and item_code in window["items"]
	]
	if len(dates) == 1:
		return _("Return by {0}").format(dates[0][1])
	return " · ".join(_("{0} by {1}").format(f"{qty:g}", by) for qty, by in dates)


def format_compact_date(value, now: datetime | None = None) -> str:
	"""Drop the year when it matches the current year (e.g. 'Dec 9'); otherwise full medium date."""
	if not value:
		return ""
	dt = get_datetime(value)
	ref = now or now_datetime()
	if dt.year == ref.year:
		return Formatter.current().day(dt)  # //// Neoffice — in the language of the page
	return format_short_date(dt)


def format_day_label(
	value,
	now: datetime | None = None,
	*,
	lowercase_relative: bool = False,
	include_year: bool = False,
	with_on_prefix: bool = False,
) -> str:
	"""Unified date rule: 'Today'/'Yesterday' within 48 hours; absolute compact or medium date beyond."""
	if not value:
		return ""
	dt = get_datetime(value)
	ref = now or now_datetime()
	delta_days = (getdate(ref) - getdate(dt)).days
	if delta_days == 0:
		return _("today") if lowercase_relative else _("Today")
	if delta_days == 1:
		return _("yesterday") if lowercase_relative else _("Yesterday")
	formatted = format_short_date(dt) if include_year else format_compact_date(dt, ref)
	return _("on {0}").format(formatted) if with_on_prefix else formatted


def _has_time_component(value) -> bool:
	if isinstance(value, datetime):
		return True
	if isinstance(value, str):
		return ":" in value
	return False


def format_time_label(value) -> str:
	if not value:
		return ""
	return Formatter.current().time(value)  # //// Neoffice — "18:20" where the language counts so


def format_event_timestamp(value, now: datetime | None = None) -> str:
	if not value:
		return ""
	dt = get_datetime(value)
	ref = now or now_datetime()
	time_str = format_time_label(dt)
	delta_days = (getdate(ref) - getdate(dt)).days
	if delta_days == 0:
		return _("Today, {0}").format(time_str)
	if delta_days == 1:
		return _("Yesterday, {0}").format(time_str)
	if dt.year == ref.year:
		day_month = Formatter.current().day(dt)  # //// Neoffice — in the language of the page
		return _("{0}, {1}").format(day_month, time_str)
	return _("{0}, {1}").format(format_short_date(dt), time_str)


def format_money_plain(amount: float, currency: str | None) -> str:
	return Formatter.current().money_text(amount, currency)


def format_item_count(count: int) -> str:
	return _("1 unit") if count == 1 else _("{0} units").format(count)


def build_product_summary(items: list[dict]) -> dict:
	if not items:
		return {"primary_title": _("Order items"), "extra_count": 0, "thumbnails": []}
	primary_title = cstr(items[0].get("title") or items[0].get("item_code"))
	extra_count = max(len(items) - 1, 0)
	thumbnails = [item.get("image") for item in items[:3]]
	return {
		"primary_title": primary_title,
		"extra_count": extra_count,
		"thumbnails": thumbnails,
	}


def _read_orders_package_signals(order_names: list[str]) -> dict[str, dict]:
	"""Batch-read package counts, holds, latest shipment statuses, and delivery dates for list rows."""
	signals = {
		name: {
			"packages_count": 0,
			"delivered_count": 0,
			"shipped_count": 0,
			"out_for_delivery": False,
			"preparing_count": 0,
			"held": None,
			"allocated_qty": 0.0,
			"delivered_at": None,
		}
		for name in order_names
	}
	if not order_names:
		return signals

	dn_items = frappe.get_all(
		"Delivery Note Item",
		filters={"against_sales_order": ["in", order_names], "docstatus": ["<", 2]},
		fields=["parent", "against_sales_order", "qty"],
	)
	if not dn_items:
		return signals

	dn_to_orders: dict[str, set[str]] = {}
	dn_qty_by_order: dict[tuple[str, str], float] = {}
	for row in dn_items:
		dn = cstr(row.parent)
		so = cstr(row.against_sales_order)
		dn_to_orders.setdefault(dn, set()).add(so)
		dn_qty_by_order[(dn, so)] = dn_qty_by_order.get((dn, so), 0.0) + flt(row.qty)

	notes = frappe.get_all(
		"Delivery Note",
		filters={"name": ["in", list(dn_to_orders)], "docstatus": ["<", 2], "is_return": 0},
		fields=[
			"name",
			"docstatus",
			"posting_date",
			"posting_time",
			"modified",
			"custom_fulfilment_status",
			"custom_fulfilment_on_hold",
			"custom_hold_reason",
			"custom_hold_note",
			"custom_held_at",
			"custom_delivered_at",
		],
	)
	if not notes:
		return signals

	shipments_by_dn = read_package_shipments([cstr(n.name) for n in notes])
	scans = read_delivered_scans(get_undated_shipments(notes, shipments_by_dn))

	for note in notes:
		dn_name = cstr(note.name)
		shipment = shipments_by_dn.get(dn_name)
		status = resolve_package_status(note, shipment)
		held = resolve_package_hold(note, shipment)
		is_ofd = bool(shipment and cstr(shipment.custom_shipment_status) == "Out For Delivery")
		delivered_at = get_delivered_at(note, shipment, scans)
		for so_name in dn_to_orders.get(dn_name, ()):
			sig = signals.get(so_name)
			if not sig:
				continue
			sig["packages_count"] += 1
			sig["allocated_qty"] += dn_qty_by_order.get((dn_name, so_name), 0.0)
			if held and not sig["held"]:
				sig["held"] = held
			if status == "delivered":
				sig["delivered_count"] += 1
				if delivered_at and (
					not sig["delivered_at"] or cstr(delivered_at) > cstr(sig["delivered_at"])
				):
					sig["delivered_at"] = delivered_at
			elif status == "fulfilled":
				sig["shipped_count"] += 1
				if is_ofd:
					sig["out_for_delivery"] = True
			else:
				sig["preparing_count"] += 1
	return signals


def _resolve_customer_stage(order: dict, sig: dict) -> dict:
	stage_key = order["stage"]["key"]
	if stage_key == "cancelled":
		return {"key": "cancelled", "label": _("Cancelled")}
	if stage_key == "returned":
		return {"key": "returned", "label": _("Returned")}
	if sig.get("held"):
		return {"key": "on_hold", "label": _("On hold")}
	if pickup_view.is_pickup_stage(
		order["stage"]
	):  # //// Neoffice — collected in store: nothing is packed or shipped
		return pickup_view.describe_badge(order["stage"])
	if stage_key == "delivered":
		# //// Neoffice — the stage's own word: "Completed" where nothing is delivered (lifecycle.describe_state)
		return {"key": "delivered", "label": order["stage"]["label"]}
	if stage_key == "partly_fulfilled":
		if sig.get("delivered_count", 0) > 0:
			return {"key": "partly_delivered", "label": _("Partly delivered")}
		return {"key": "partly_fulfilled", "label": _("Partly shipped")}
	if stage_key in ("shipped", "fulfilled"):
		if sig.get("out_for_delivery"):
			return {"key": "out_for_delivery", "label": _("Out for delivery")}
		return {"key": "shipped", "label": _("In transit")}
	if stage_key == "packed":
		return {"key": "packed", "label": _("Packed")}
	if stage_key == "delivery_note_drafted":
		return {"key": "delivery_note_drafted", "label": _("Preparing")}
	if stage_key == "to_fulfil":
		return {"key": "to_fulfil", "label": _("Preparing")}
	if stage_key == "confirmation_pending":
		return {"key": "confirmation_pending", "label": _("Order placed")}
	return order["stage"]


def has_only_cards(order: dict, cards: set[str] | None = None) -> bool:  # //// Neoffice
	cards = get_card_items() if cards is None else cards
	return all(line["item_code"] in cards for line in order["items"])


def describe_without_delivery(
	order: dict, badge: dict, payment: str, cards: set[str] | None = None
) -> tuple[dict, str, str]:
	"""//// Neoffice — the badge, the headline and the line under it of an order nothing is carried for: gift cards
	alone, sent by email once paid, or a service taken at the office."""
	only_cards = has_only_cards(order, cards)
	due = only_cards and payment in ("pending", "partially_paid")
	if badge["key"] == "delivered" and not due and not order.get("gift_cards_due"):
		sent = only_cards and payment != "refunded"
		return badge, _("Sent by email") if sent else badge["label"], ""
	if badge["key"] in ("to_fulfil", "delivered"):
		badge = {"key": "to_fulfil", "label": _("Confirmed")}
		return (
			badge,
			_("Order placed"),
			_("Confirmed {0}").format(format_day_label(order.get("placed_on"), lowercase_relative=True)),
		)
	return badge, "", ""


def _resolve_bucket(badge_key: str) -> str:
	if badge_key == "on_hold":
		return "attention"
	if badge_key in ("delivered", "partially_returned"):
		return "delivered"
	if badge_key in ("cancelled", "returned"):
		return "closed"
	return "active"


def _build_list_next_step(
	order: dict,
	badge: dict,
	sig: dict,
	payment_state: dict,
	return_period: int,
	refunded: float = 0,  # //// Neoffice — what went back to the buyer, on a card too
) -> tuple[str, bool, str]:
	"""Return `(summary_text, is_urgent, hold_reason)` without echoing the status badge label."""
	key = badge["key"]
	currency = order["currency"]
	total_amount = flt(order.get("rounded_total") or order.get("grand_total"))
	# //// Neoffice — what was given back, not the order's total: a part of it may never have been paid.
	given_back = flt(refunded) or total_amount

	if key == "on_hold" and sig.get("held"):
		reason = cstr(sig["held"].get("reason") or _("Needs your confirmation"))
		return _("Action needed · {0}").format(reason), True, reason

	if key == "cancelled":
		if payment_state["key"] == "refunded":
			# //// Neoffice — `given_back` in place of the order's total
			return _("Refunded {0}").format(format_money_plain(given_back, currency)), False, ""
		if payment_state["key"] == "partially_refunded":
			return _("Refund partially issued"), False, ""
		if payment_state["key"] in ("paid", "partially_paid"):
			return _("Refund pending"), False, ""
		return _("Not charged"), False, ""

	if key == "returned":
		if payment_state["key"] == "refunded":
			# //// Neoffice — `given_back` in place of the order's total
			return _("Refunded {0}").format(format_money_plain(given_back, currency)), False, ""
		if payment_state["key"] == "partially_refunded":
			return _("Refund partially issued"), False, ""
		return _("Return completed"), False, ""

	if key == "delivered":
		delivered_date = format_day_label(sig.get("delivered_at"), lowercase_relative=True)
		parts = [_("Delivered {0}").format(delivered_date)] if delivered_date else [_("All items delivered")]
		if pickup_view.is_pickup_stage(order["stage"]):  # //// Neoffice
			parts = [
				_("Collected {0}", context="Store pickup").format(delivered_date)
				if delivered_date
				else _("Collected", context="Store pickup")
			]
		if return_period:
			windows = read_return_windows(order["name"], return_period)
			if label := format_return_label(windows, RETURN_SUMMARIES):
				parts.append(label)
		return " · ".join(parts), False, ""

	if pickup_view.is_pickup_stage(order["stage"]):  # //// Neoffice — see pickup_view.py
		due = total_amount if payment_state["key"] == "at_pickup" else 0
		return pickup_view.get_next_step(key, format_money_plain(due, currency) if due else ""), False, ""

	if key in ("partly_delivered", "partly_fulfilled"):
		total_qty = sum(flt(item["qty"]) for item in order["items"])
		unfulfilled = max(int(round(total_qty - sig.get("allocated_qty", 0.0))), 0)
		parts = []
		if sig.get("delivered_count"):
			n = sig["delivered_count"]
			parts.append(_("1 package delivered") if n == 1 else _("{0} packages delivered").format(n))
		if sig.get("shipped_count"):
			n = sig["shipped_count"]
			parts.append(_("1 in transit") if n == 1 else _("{0} in transit").format(n))
		if sig.get("preparing_count"):
			n = sig["preparing_count"]
			parts.append(_("1 preparing") if n == 1 else _("{0} preparing").format(n))
		if unfulfilled > 0:
			parts.append(
				_("1 unit awaiting shipment")
				if unfulfilled == 1
				else _("{0} units awaiting shipment").format(unfulfilled)
			)
		return " · ".join(parts) if parts else _("Shipping in separate packages"), False, ""

	if key == "out_for_delivery":
		if payment_state["key"] == "cod":
			return (
				_("Arriving today · Pay {0} on delivery").format(format_money_plain(total_amount, currency)),
				False,
				"",
			)
		return _("Arriving today with courier"), False, ""

	if key == "shipped":
		if payment_state["key"] == "cod":
			return (
				_("On the way · Pay {0} on delivery").format(format_money_plain(total_amount, currency)),
				False,
				"",
			)
		return _("On the way to your address"), False, ""

	if key in ("packed", "delivery_note_drafted"):
		return _("Packing your items for dispatch"), False, ""

	if key == "to_fulfil":
		return _("Confirmed · Ships soon"), False, ""

	if key == "confirmation_pending":
		if payment_state["key"] == "cod":
			return _("Awaiting store confirmation · Cash on delivery"), False, ""
		return _("Awaiting store confirmation"), False, ""

	return "", False, ""


def describe_customer_payment(order, paid_orders: dict) -> dict:
	"""//// Neoffice — an order taken at the office carries the cash-on-delivery a new order gets by default
	(order_access.set_default_payment_mode): nobody chose it, so the customer is not told to pay at the door."""
	state = describe_payment_state(order, paid_orders)
	if state["key"] == "cod" and order.order_type != "Shopping Cart":
		return {"key": "pending", "label": _("Payment pending")}
	if state["key"] == "at_pickup":  # //// Neoffice — the merchant's words are « to collect »
		return {"key": "at_pickup", "label": _("To pay in store")}
	return state


def is_payable(order, state_key: str, paid_amount: float) -> bool:
	"""//// Neoffice — no « Pay » for what is paid another way: on delivery, by a transfer and its slip, on account, in store,
	or on the invoice (ERPNext's amount only counts what was paid against the order itself)."""
	if order.get("custom_ecommerce_payment_mode") in (TRANSFER, ACCOUNT, PICKUP):
		return False
	if state_key not in ("pending", "partially_paid") or read_credited_off([order.name]):
		return False  # //// Neoffice — ERPNext would ask for what came back too: the invoice asks for the rest alone
	return state_key == "pending" or abs(paid_amount - flt(order.advance_paid)) < 0.01


def build_order_list_view(page: int = 1, page_size: int = 10, status_filter: str = "all") -> dict:
	shopper = shopper_account.get_shopper()
	status_filter = status_filter if status_filter in LIST_FILTERS else "all"
	page = max(cint(page), 1)
	page_size = min(max(cint(page_size), 1), 50)

	sales_order = frappe.qb.DocType("Sales Order")
	from pypika import Order as PypikaOrder

	# //// Neoffice — and the customer's orders, which the old /orders listed (order_access.CUSTOMER_ACCESS)
	condition = get_shopper_order_condition(shopper) | get_customer_order_condition(shopper)
	all_names = (
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where(condition)
		.orderby(sales_order.creation, order=PypikaOrder.desc)
		.limit(MAX_FILTER_SCAN)
		.run(pluck=True)
	)
	if not all_names:
		return {
			"orders": [],
			"total": 0,
			"all_total": 0,
			"page": 1,
			"page_size": page_size,
			"page_count": 1,
			"filter": status_filter,
			"counts": {k: 0 for k in LIST_FILTERS},
			"attention_orders": [],
		}

	raw_orders = read_order_results(all_names, (), include_tags=False)
	str_names = [cstr(name) for name in all_names if cstr(name) in raw_orders]
	signals = _read_orders_package_signals(str_names)
	so_meta = {
		cstr(r.name): r
		for r in frappe.get_all(
			"Sales Order",
			filters={"name": ["in", str_names]},
			fields=[
				"name",
				"docstatus",
				"currency",
				"conversion_rate",
				"grand_total",
				"rounded_total",
				"custom_ecommerce_payment_mode",
				"order_type",  # //// Neoffice — see describe_customer_payment
				"skip_delivery_note",  # //// Neoffice — see describe_without_delivery
			],
		)
	}
	paid_orders = read_paid_orders(str_names, orders=so_meta)
	return_period = cint(frappe.get_cached_value("Commera Settings", "Commera Settings", "return_period"))

	enriched = []
	counts = {k: 0 for k in LIST_FILTERS}
	attention_orders = []
	cards = None  # //// Neoffice — the gift card items, read once and only for a shop that sold some
	for name in str_names:
		order = shopper_account.without_staff_fields(raw_orders[name])
		sig = signals.get(name, {})
		meta = so_meta.get(name)
		payment_state = (
			# //// Neoffice — describe_customer_payment
			describe_customer_payment(meta, paid_orders) if meta else {"key": "paid", "label": _("Paid")}
		)
		badge = _resolve_customer_stage(order, sig)
		bucket = _resolve_bucket(badge["key"])
		next_step, is_urgent, hold_reason = _build_list_next_step(
			order,
			badge,
			sig,
			payment_state,
			return_period,
			(paid_orders.get(name) or {}).get("refunded"),  # //// Neoffice
		)
		if meta and owes_no_delivery(meta):  # //// Neoffice — "Ships soon" for what is never shipped
			if cards is None:
				cards = get_card_items()
			badge, headline, _under = describe_without_delivery(order, badge, payment_state["key"], cards)
			next_step, bucket = headline or next_step, _resolve_bucket(badge["key"])
		item_count = int(sum(flt(i["qty"]) for i in order["items"]))
		product_summary = build_product_summary(order["items"])
		total_amount = flt(order.get("rounded_total") or order.get("grand_total"))

		row = {
			**order,
			"short_id": short_order_id(name),
			"badge": badge,
			"bucket": bucket,
			"next_step": next_step,
			"hold_reason": hold_reason,
			"is_urgent": is_urgent,
			"item_count": item_count,
			"item_count_label": format_item_count(item_count),
			"product_summary": product_summary,
			"payment_state": payment_state,
			"total_amount": total_amount,
			"is_closed_total": badge["key"] in ("cancelled", "returned"),
		}
		enriched.append(row)
		counts["all"] += 1
		counts[bucket] += 1
		if bucket == "attention":
			attention_orders.append(row)

	filtered = enriched if status_filter == "all" else [r for r in enriched if r["bucket"] == status_filter]
	total = len(filtered)
	page_count = max(((total + page_size - 1) // page_size), 1)
	page = min(page, page_count)
	start = (page - 1) * page_size
	page_rows = filtered[start : start + page_size]
	for row in page_rows:  # //// Neoffice — a gift card shows itself here too, as on the page of its order
		first = row["items"][:1]
		add_order_card_looks(row["name"], first)
		row["product_summary"]["card"] = (
			first[0]["gift_card"]["drawing"] if first and first[0].get("gift_card") else None
		)

	return {
		"orders": page_rows,
		"total": total,
		"all_total": counts["all"],
		"page": page,
		"page_size": page_size,
		"page_count": page_count,
		"filter": status_filter,
		"counts": counts,
		"attention_orders": attention_orders,
	}


def _read_shipment_events_map(shipment_names: list[str]) -> dict[str, list[dict]]:
	if not shipment_names:
		return {}
	now = now_datetime()
	events_by_shipment: dict[str, list[dict]] = {}
	for ev in frappe.get_all(
		"Shipping Tracking Event",
		filters={"parent": ["in", shipment_names], "parenttype": "Shipment"},
		fields=["parent", "timestamp", "status", "location", "message"],
		order_by="timestamp desc",
	):
		events_by_shipment.setdefault(cstr(ev.parent), []).append(
			{
				"timestamp": cstr(ev.timestamp),
				"time_label": format_event_timestamp(ev.timestamp, now),
				"status": normalize_carrier_status(ev.status),
				"location": cstr(ev.location or ""),
				"message": cstr(ev.message or normalize_carrier_status(ev.status)),
			}
		)
	return events_by_shipment


# //// Neoffice — upstream wrote to the site's outgoing mailbox, a sender that often nobody reads. The buyer of an order
# //// writes to the contact of the shop's other pages (shop_contact.py), its contact page when it gives none.
def _get_support_contact(order_name: str = "") -> dict:
	email = get_contact()["email"]
	subject = _("Order {0}").format(order_name) if order_name else _("Order support")
	return {"email": email, "href": get_contact_link(subject), "is_email": bool(email)}


def _format_stepper_timestamp(raw_ts, now: datetime, *, show_time_today: bool = False) -> tuple[str, str]:
	delta_days = (getdate(now) - getdate(raw_ts)).days
	short_date = format_short_date(raw_ts)
	if delta_days == 0:
		if show_time_today and _has_time_component(raw_ts):
			time_str = format_time_label(raw_ts)
			return time_str, _("{0}, {1}").format(short_date, time_str)
		return _("Today"), short_date
	return format_compact_date(raw_ts, now), short_date


def _build_stepper(
	badge_key: str,
	placed_on,
	packages: list[dict],
	unfulfilled_items: list[dict],
	payment_summary: dict | None = None,
	returned_on=None,
	now: datetime | None = None,
) -> list[dict]:
	now = now or now_datetime()

	if badge_key == "cancelled":
		return []

	if badge_key == "returned":
		delivered_dates = [p.get("delivered_at") for p in packages if p.get("delivered_at")]
		delivered_ts = max(delivered_dates) if delivered_dates else None
		refunded = bool(payment_summary and payment_summary.get("state_key") == "refunded")
		refunded_label = payment_summary.get("refunded_on_label", "") if payment_summary else ""
		specs = [
			("delivered", _("Delivered"), delivered_ts, "done"),
			("returned", _("Returned"), returned_on or delivered_ts, "done" if refunded else "current"),
			("refunded", _("Refunded"), None, "done" if refunded else "upcoming"),
		]
		steps = []
		for key, label, raw_ts, state in specs:
			date_label = ""
			full_date = ""
			if key == "refunded" and refunded and refunded_label:
				date_label = format_compact_date(refunded_label, now) if refunded_label else ""
				full_date = refunded_label
			elif raw_ts and state in ("done", "current"):
				date_label, full_date = _format_stepper_timestamp(
					raw_ts, now, show_time_today=(key == "delivered")
				)
			steps.append(
				{
					"key": key,
					"label": label,
					"sublabel": "",
					"state": state,
					"sr_state": _("Completed")
					if state == "done"
					else (_("Current step") if state == "current" else _("Upcoming")),
					"date": date_label,
					"full_date": full_date,
				}
			)
		return steps

	rank_map = {
		"confirmation_pending": 0,
		"to_fulfil": 1,
		"delivery_note_drafted": 1,
		"packed": 1,
		"on_hold": 1,
		"partly_fulfilled": 2,
		"shipped": 2,
		"fulfilled": 2,
		"out_for_delivery": 2,
		"partly_delivered": 3,
		"delivered": 3,
	}
	current = rank_map.get(badge_key, 0)

	shipped_dates = [p.get("fulfilled_at") for p in packages if p.get("fulfilled_at")]
	delivered_dates = [p.get("delivered_at") for p in packages if p.get("delivered_at")]
	created_dates = [p.get("created_at") for p in packages if p.get("created_at")]

	earliest_ship = min(shipped_dates) if shipped_dates else None
	latest_delivered = max(delivered_dates) if delivered_dates else None

	# Preparing date: earliest package creation or placement/confirmation date,
	# clamped chronologically between placed_on and earliest shipment/delivery.
	prep_ts = min(created_dates) if created_dates else (placed_on if current >= 1 else None)
	if prep_ts and earliest_ship and getdate(prep_ts) > getdate(earliest_ship):
		prep_ts = earliest_ship
	if prep_ts and latest_delivered and getdate(prep_ts) > getdate(latest_delivered):
		prep_ts = latest_delivered
	if prep_ts and placed_on and getdate(prep_ts) < getdate(placed_on):
		prep_ts = placed_on

	# Fixed 4-step mental model: Placed -> Preparing -> Shipped -> Delivered.
	# Each step keeps its own factual date (Shipped always uses earliest_ship; partial delivery sits on Delivered).
	prep_sub = _("On hold") if badge_key == "on_hold" else ""
	ship_sub = _("Partly shipped") if badge_key == "partly_fulfilled" else ""

	delivered_count = sum(1 for p in packages if p.get("status") == "delivered" and not p.get("all_returned"))
	deliv_sub = ""
	if badge_key == "partly_delivered":
		deliv_sub = _("1 package") if delivered_count <= 1 else _("{0} packages").format(delivered_count)

	steps_spec = [
		("placed", _("Placed"), "", placed_on),
		("preparing", _("Preparing"), prep_sub, prep_ts),
		("shipped", _("Shipped"), ship_sub, earliest_ship),
		("delivered", _("Delivered"), deliv_sub, latest_delivered),
	]
	has_unshipped = bool(unfulfilled_items)
	result = []
	for idx, (key, label, sublabel, raw_ts) in enumerate(steps_spec):
		if idx < current or (badge_key == "delivered" and idx <= 3):
			# On split orders with items still awaiting shipment, show Shipped as partial rather than fully checked.
			state = "partial" if (key == "shipped" and has_unshipped) else "done"
		elif idx == current:
			state = "hold" if (badge_key == "on_hold" and idx == 1) else "current"
		else:
			state = "upcoming"

		show_date = state in ("done", "partial", "current") and bool(raw_ts)
		date_label = ""
		full_date = ""
		if show_date:
			# Show time of day for same-day Shipped/Delivered milestones; compact date for earlier days.
			date_label, full_date = _format_stepper_timestamp(
				raw_ts, now, show_time_today=(key in ("shipped", "delivered"))
			)

		sr_state = {
			"done": _("Completed"),
			"partial": _("Partly completed"),
			"current": _("Current step"),
			"hold": _("Paused — action needed"),
			"upcoming": _("Upcoming"),
		}[state]

		result.append(
			{
				"key": key,
				"label": label,
				"sublabel": sublabel if state in ("current", "hold") else "",
				"state": state,
				"sr_state": sr_state,
				"date": date_label,
				"full_date": full_date,
			}
		)
	return result


def _get_pickup_store(store: str) -> dict | None:
	return pickup_view.get_place(
		store
	)  # //// Neoffice — with its hours, as the checkout and the e-mail say it


def build_order_detail_view(order_id: str, order_key: str | None = None) -> dict:
	order = shopper_account.get_order(order_id, order_key)
	order_name = cstr(order["name"])
	is_owner = order["access"] == OWNER_ACCESS
	is_limited = order["access"] == "limited"

	so_doc = frappe.get_doc("Sales Order", order_name)
	packages_raw, unfulfilled_raw = read_order_packages(
		order_name, so_doc.items, order_status=so_doc.custom_ecommerce_status
	)
	for package in packages_raw:  # //// Neoffice
		if is_number_early(package["status"], package["label"]):
			package["tracking"] = None

	shipment_names = [p["shipment"] for p in packages_raw if p.get("shipment")]
	shipment_statuses = {}
	if shipment_names:
		for sh in frappe.get_all(
			"Shipment",
			filters={"name": ["in", shipment_names]},
			fields=["name", "custom_shipment_status"],
		):
			shipment_statuses[cstr(sh.name)] = cstr(sh.custom_shipment_status)
	events_by_shipment = _read_shipment_events_map(shipment_names)

	invoice_url = None
	return_info = {
		"can_return": False,
		"return_by": None,
		"return_by_label": "",
		"return_headline": "",
		"windows": [],
		"reasons": [],
		"returned_items": [],
		"pending_items": [],
	}
	if is_owner and not order["is_cancelled"]:
		invoice_url = shopper_account.get_invoice_url(order_name)
		raw_ret = shopper_account.get_return_options(order_name)
		return_info = {
			**raw_ret,
			"return_by_label": format_short_date(raw_ret["return_by"]),
			"return_headline": format_return_label(raw_ret["windows"], RETURN_HEADLINES),
		}

	returned_set = set(return_info.get("returned_items") or [])
	# //// Neoffice — a request has its own card, which says where it is: only a return begun by the office marks the line.
	returns = build_return_cards(order) if is_owner else []
	pending_return_set = set(return_info.get("pending_items") or [])
	pending_return_set -= {code for card in returns if card["can_cancel"] for code in card["item_codes"]}

	items_by_line = {cstr(item["line_id"]): item for item in order["items"]}
	items_by_code = {cstr(item["item_code"]): item for item in order["items"]}

	def hydrate_line(raw_line: dict) -> dict:
		base = (
			items_by_line.get(cstr(raw_line.get("so_detail")))
			or items_by_code.get(cstr(raw_line.get("item_code")))
			or {}
		)
		qty = flt(raw_line.get("qty"))
		rate = flt(raw_line.get("rate") or base.get("rate"))
		amount = flt(raw_line.get("amount")) if raw_line.get("amount") is not None else flt(qty * rate)
		code = cstr(raw_line.get("item_code") or base.get("item_code"))
		return {
			"line_id": cstr(raw_line.get("so_detail") or base.get("line_id") or code),
			"item_code": code,
			"title": base.get("title") or code,
			"size": base.get("size"),
			"image": base.get("image"),
			"qty": int(qty) if qty.is_integer() else qty,
			"rate": rate,
			"amount": amount,
			"is_returned": code in returned_set,
			"is_return_pending": code in pending_return_set,
			"source_note": base.get("source_note"),  # //// Neoffice — the stock the line comes from, its date
			"gift_card": base.get("gift_card"),  # //// Neoffice — a gift card shows itself (commera_loyalty)
		}

	unfulfilled_items = (
		[]
		if order["is_cancelled"] or order["stage"]["key"] == "returned"
		else [hydrate_line(l) for l in unfulfilled_raw]
	)

	is_store_pickup = bool(
		cint(so_doc.get("custom_is_store_pickup"))
	)  # //// Neoffice — read before the packages
	packages = []
	held_packages = []
	total_packages = len(packages_raw)
	has_unfulfilled = bool(unfulfilled_items)

	for pkg in packages_raw:
		sh_name = pkg.get("shipment")
		sh_status = shipment_statuses.get(sh_name, "") if sh_name else ""
		events = events_by_shipment.get(sh_name, []) if sh_name else []
		if (
			is_store_pickup and pkg["status"] == "fulfilled"
		):  # //// Neoffice — what left the store was handed over
			pkg = {**pkg, "status": "delivered", "delivered_at": pkg.get("fulfilled_at")}
		pkg_lines = [hydrate_line(line) for line in pkg.get("lines") or []]
		pkg_qty_total = int(sum(flt(l["qty"]) for l in pkg_lines))
		all_returned = bool(pkg_lines) and all(l["is_returned"] for l in pkg_lines)
		is_unshipped_hold = (
			bool(pkg.get("held")) and pkg["status"] == "in_progress" and not pkg.get("tracking")
		)

		if all_returned:
			pkg_badge = {"key": "returned", "label": _("Returned")}
			delivered_date = format_short_date(pkg.get("delivered_at"))
			pkg_subtitle = (
				_("Originally delivered {0}").format(delivered_date)
				if delivered_date
				else _("Items returned")
			)
		elif pkg.get("held"):
			pkg_badge = {"key": "on_hold", "label": _("On hold")}
			pkg_subtitle = cstr(pkg["held"].get("reason") or _("Held at fulfilment"))
			held_packages.append(
				{
					"no": pkg["no"],
					"reason": cstr(pkg["held"].get("reason") or _("On hold")),
					"note": cstr(pkg["held"].get("note") or ""),
				}
			)
		elif pkg["status"] == "delivered":
			pkg_badge = {"key": "delivered", "label": _("Delivered")}
			delivered_date = format_day_label(pkg.get("delivered_at"), lowercase_relative=True)
			pkg_subtitle = _("Delivered {0}").format(delivered_date) if delivered_date else _("Delivered")
		elif pkg["status"] == "fulfilled":
			if sh_status == "Out For Delivery":
				pkg_badge = {"key": "out_for_delivery", "label": _("Out for delivery")}
				pkg_subtitle = _("Out with courier")
			else:
				pkg_badge = {"key": "shipped", "label": _("In transit")}
				pkg_subtitle = _("No delivery estimate yet")
		else:
			pkg_badge = {"key": "delivery_note_drafted", "label": _("Preparing")}
			pkg_subtitle = _("Being packed for dispatch")

		# Consistent package naming: never promise "of 2" when unfulfilled items are still unallocated!
		if is_unshipped_hold and total_packages == 1:
			pkg_title = _("Items on hold")
		elif total_packages > 1 and not has_unfulfilled:
			pkg_title = _("Package {0} of {1}").format(pkg["no"], total_packages)
		elif total_packages > 1:
			pkg_title = _("Package {0}").format(pkg["no"])
		elif all_returned:
			pkg_title = _("Returned package")
		else:
			pkg_title = _("Package")

		# Suppress redundant package badge on single-package or single-group hold cards where title/header already shows it.
		show_badge = (total_packages > 1 or has_unfulfilled) and not (
			is_unshipped_hold and total_packages == 1
		)

		# //// Neoffice — each parcel says where it is itself, as on the account's deliveries.
		parcel_state = get_parcel_state(
			pkg["status"], frappe._dict(custom_shipment_status=sh_status), bool(pkg.get("held"))
		)
		packages.append(
			{
				# //// Neoffice — see above
				"headline": _("Returned", context="Parcel")
				if all_returned
				else get_parcel_headline(parcel_state, pkg.get("delivered_at"), is_store_pickup),
				"steps": get_parcel_steps(parcel_state, is_store_pickup),
				"id": pkg["id"],
				"no": pkg["no"],
				"total_packages": total_packages,
				"title": pkg_title,
				"status": pkg["status"],
				"badge": pkg_badge,
				"show_badge": show_badge,
				"all_returned": all_returned,
				"subtitle": pkg_subtitle,
				"held": pkg.get("held"),
				"tracking": pkg.get("tracking"),
				"show_track_cta": bool(
					pkg.get("tracking") and pkg["tracking"].get("url") and not all_returned
				),
				"events": events,
				"latest_event": events[0] if events else None,
				"older_events": events[1:] if len(events) > 1 else [],
				"lines": pkg_lines,
				"item_count_label": format_item_count(pkg_qty_total),
				"created_at": pkg.get("created_at"),
				"fulfilled_at": pkg.get("fulfilled_at"),
				"delivered_at": pkg.get("delivered_at"),
			}
		)

	sig = {
		"packages_count": len(packages),
		"delivered_count": sum(1 for p in packages if p["status"] == "delivered" and not p["all_returned"]),
		"shipped_count": sum(1 for p in packages if p["status"] == "fulfilled"),
		"out_for_delivery": any(p["badge"]["key"] == "out_for_delivery" for p in packages),
		"preparing_count": sum(1 for p in packages if p["status"] == "in_progress"),
		"held": held_packages[0] if held_packages else None,
		"allocated_qty": sum(flt(l["qty"]) for p in packages for l in p["lines"]),
		"delivered_at": max((p["delivered_at"] for p in packages if p.get("delivered_at")), default=None),
	}
	badge = _resolve_customer_stage(order, sig)

	# //// Neoffice — read once, for the totals and for the day it was paid
	receipts = read_orders_payments_batch([order_name], orders={order_name: so_doc})
	paid_orders = read_paid_orders([order_name], orders={order_name: so_doc}, allocated_by_order=receipts)
	payment_totals = paid_orders.get(order_name) or frappe._dict(received=0.0, refunded=0.0, refunded_on=None)
	payment_state = describe_customer_payment(so_doc, paid_orders)  # //// Neoffice
	total_amount = flt(order.get("rounded_total") or order.get("grand_total"))
	refunded_amount = flt(payment_totals.get("refunded"))
	paid_amount = flt(payment_totals.get("received"))
	cod_due_amount = (
		max(total_amount - paid_amount, 0.0)
		if (payment_state["key"] == "cod" and not order["is_cancelled"] and badge["key"] != "returned")
		else 0.0
	)
	# //// Neoffice — what is left to pay to the shop that hands the order over
	due_in_store = (
		0.0
		if is_limited or order["is_cancelled"]
		else pickup_view.get_due_in_store(
			order.get("payment_mode"), payment_state["key"], total_amount, paid_amount
		)
	)
	payment_method = None if is_limited else describe_payment_method(order.get("payment_mode"))
	if so_doc.order_type != "Shopping Cart" and order.get("payment_mode") == "COD":
		payment_method = None  # //// Neoffice — see describe_customer_payment
	# //// Neoffice — « Pay at Pickup » is what the buyer chose, not how the money came: it may have come by a transfer.
	received = receipts[order_name].payments if receipts.get(order_name) else []
	paid_in_store = bool(received) and all(was_taken_at_the_counter(row["entry"]) for row in received)
	if received and order.get("payment_mode") == PICKUP:
		payment_method = None
	receipt = {} if is_limited else get_order_gateway_details([order_name]).get(order_name, {})

	payment_summary = {
		"state_key": payment_state["key"],
		"label": payment_state["label"],
		# //// Neoffice — a free order reads « no payment due », never « paid ».
		"nothing_due": bool(payment_state["key"] == "paid" and payment_totals.get("zero_due"))
		and not is_offline(order.get("payment_mode")),
		"method": payment_method,
		# //// Neoffice — only a provider gets the money back itself: nothing is « refunded to On Account ».
		# //// Neoffice — nor is the whole of it when a gift card paid a part: that part goes back on the card.
		"refunded_to": None
		if (is_offline(order.get("payment_mode")) and order.get("payment_mode") != GIFT_CARD)
		or order.get("payment_mode") == "COD"
		or 0 < get_amount_paid_by_card(so_doc) < paid_amount
		else payment_method,
		"paid_amount": paid_amount,
		"paid_on_label": get_paid_day(receipts.get(order_name)),  # //// Neoffice
		"refunded_amount": refunded_amount,
		"net_paid": max(paid_amount - refunded_amount, 0.0),
		"refunded_on_label": format_short_date(payment_totals.get("refunded_on"))
		if payment_totals.get("refunded_on")
		else "",
		"cod_due_amount": cod_due_amount,
		"due_in_store": due_in_store,  # //// Neoffice
		"paid_in_store": paid_in_store,  # //// Neoffice
		"is_not_charged": payment_state["key"] == "not_charged",
		"receipt": receipt.get("receipt"),
		"receipt_label": receipt.get("receipt_label"),
		"paid_from": receipt.get("paid_from"),
	}

	# Reconciled order discounts + tax ratio for accurate return refund estimates
	discount_rows = get_order_discount_rows(so_doc)
	items_subtotal = flt(order.get("total"))
	exclusive_tax_total = sum(flt(t["amount"]) for t in order.get("taxes") or [] if not t.get("included"))
	order_discount_total = sum(flt(d["amount"]) for d in discount_rows)
	net_merchandise_total = max(items_subtotal - order_discount_total + exclusive_tax_total, 0.0)
	refund_multiplier = (net_merchandise_total / items_subtotal) if items_subtotal > 0 else 1.0
	has_return_tax_adjustment = exclusive_tax_total > 0 or order_discount_total > 0

	returnable_items = []
	if is_owner and return_info.get("can_return"):
		for item in order["items"]:
			code = cstr(item["item_code"])
			if code in returned_set or code in pending_return_set:
				continue
			eligible_qty = flt(return_info["eligible"].get(code))
			if eligible_qty > 0:
				rate = flt(item["rate"])
				returnable_items.append(
					{
						"item_code": code,
						"title": item["title"],
						"size": item.get("size"),
						"image": item.get("image"),
						"max_qty": int(eligible_qty) if eligible_qty.is_integer() else eligible_qty,
						"rate": rate,
						"refund_per_unit": round(rate * refund_multiplier, 2),
						"return_by_label": format_item_return_dates(code, return_info["windows"]),
					}
				)

	can_return = bool(returnable_items)
	can_cancel = is_owner and can_cancel_order(
		so_doc, check_owner=False, has_held_packages=bool(held_packages)
	)

	cancelled_on_phrase = (
		format_day_label(so_doc.modified, lowercase_relative=True, include_year=True, with_on_prefix=True)
		if order["is_cancelled"]
		else ""
	)
	cancelled_on_label = format_short_date(so_doc.modified) if order["is_cancelled"] else ""
	returned_on = None
	if badge["key"] == "returned":
		ret_notes = frappe.get_all(
			"Delivery Note Item",
			filters={"against_sales_order": order_name, "docstatus": 1, "qty": ["<", 0]},
			fields=["parent"],
			limit=1,
		)
		if ret_notes:
			returned_on = frappe.db.get_value("Delivery Note", ret_notes[0].parent, "posting_date")

	hero_headline, hero_subline = _build_hero_copy(
		order,
		badge,
		sig,
		packages,
		unfulfilled_items,
		payment_summary,
		return_info,
		can_cancel,
		cancelled_on_phrase,
	)
	no_delivery = owes_no_delivery(so_doc)  # //// Neoffice
	if no_delivery:  # //// Neoffice
		badge, headline, subline = describe_without_delivery(order, badge, payment_state["key"])
		if headline:
			hero_headline, hero_subline = headline, subline
	stepper = _build_stepper(
		badge["key"],
		order["placed_on"],
		packages,
		unfulfilled_items,
		payment_summary=payment_summary,
		returned_on=returned_on,
	)

	# //// Neoffice — an order collected in store has its own title, its own steps, and says where to come (pickup_view.py)
	visit = None
	if is_store_pickup:
		visit = pickup_view.describe_visit(
			badge["key"],
			None if is_limited else _get_pickup_store(cstr(so_doc.get("custom_store") or "")),
			due_in_store,
		)
		since, collected_on = order["stage"].get("since"), sig["delivered_at"]
		told = pickup_view.write_headline(
			badge["key"],
			f"{format_day_label(since, lowercase_relative=True)}, {format_time_label(since)}"
			if since
			else "",
			format_day_label(collected_on, lowercase_relative=True, include_year=True, with_on_prefix=True),
			(return_info.get("return_headline") or "") if can_return else "",
			can_cancel,
		)
		hero_headline, hero_subline = told or (hero_headline, hero_subline)
		if badge["key"] == "returned" and stepper:
			stepper[0]["label"] = _("Collected", context="Store pickup")
		elif badge["key"] not in ("cancelled", "on_hold"):
			dates = {"placed": order["placed_on"], "ready": since, "collected": collected_on}
			stepper = pickup_view.build_steps(
				badge["key"],
				{
					step: _format_stepper_timestamp(value, now_datetime(), show_time_today=step != "placed")
					for step, value in dates.items()
					if value
				},
			)

	unfulfilled_qty_total = int(sum(flt(i["qty"]) for i in unfulfilled_items))
	cancelled_items = (
		[
			hydrate_line(
				{
					"item_code": i["item_code"],
					"so_detail": i["line_id"],
					"qty": i["qty"],
					"rate": i["rate"],
					"amount": i["amount"],
				}
			)
			for i in order["items"]
		]
		if order["is_cancelled"]
		else []
	)
	cancelled_qty_total = int(sum(flt(i["qty"]) for i in cancelled_items))

	hold_is_address = bool(held_packages and "address" in cstr(held_packages[0].get("reason", "")).lower())

	# Specific cancel confirmation message using real payment state & amount
	if payment_summary["paid_amount"] > 0:
		paid_str = format_money_plain(payment_summary["paid_amount"], order["currency"])
		if payment_summary["refunded_to"]:  # //// Neoffice
			cancel_notice = _(
				"This cannot be undone. {0} will be refunded to your {1} once the cancellation is processed."
			).format(paid_str, payment_summary["refunded_to"])  # //// Neoffice
		else:
			cancel_notice = _(
				"This cannot be undone. {0} will be refunded to your original payment method once processed."
			).format(paid_str)
	else:
		cancel_notice = _("This cannot be undone. No payment has been collected for this order.")

	pickup_store = visit["place"] if visit else None  # //// Neoffice — read above, with its hours
	delivery_option = (
		None if (is_limited or order["is_cancelled"]) else cstr(so_doc.get("custom_delivery_option") or "")
	)
	recipient_name = None
	if not is_limited and not is_store_pickup and order.get("shipping_address"):
		recipient_name = cstr(
			order.get("customer_name") or order["shipping_address"].get("address_title") or ""
		)

	is_mine = is_owner or order["access"] == CUSTOMER_ACCESS  # //// Neoffice
	# //// Neoffice — one parcel that carries the whole order tells it alone: the order's own headline would repeat it.
	# //// Neoffice — but an order collected in store always has its own card: where to come, until when.
	parcel_tells = (
		not is_store_pickup
		and len(packages) == 1
		and not (unfulfilled_items or held_packages or badge["key"] in ("cancelled", "returned"))
	)
	return {
		# //// Neoffice — what the page of the account adds: see returns_view.py, papers_view.py and buy_again.py
		"parcel_tells": parcel_tells,
		"buy_again": get_lines_to_buy_again(order) if is_mine else None,
		"papers": get_order_papers(order_name) if is_mine else [],
		"returns": returns,
		"return_label": get_window_label(return_info["windows"]) if can_return else "",
		# //// Neoffice — an order collected in store is handed over, not delivered
		"delivered_label": get_parcel_headline("delivered", sig["delivered_at"], is_store_pickup)
		if sig["delivered_at"]
		else "",
		"order": order,
		"short_id": short_order_id(order_name),
		"is_owner": is_owner,
		"is_limited": is_limited,
		# //// Neoffice — the shopper's order or their customer's: the account's menu and the order's papers
		"is_mine": is_mine,
		"documents": get_order_documents(so_doc, is_payable(so_doc, payment_state["key"], paid_amount))
		if is_mine
		else None,
		"is_store_pickup": is_store_pickup,
		"pickup_store": pickup_store,
		"visit": visit,  # //// Neoffice — see pickup_view.describe_visit
		# //// Neoffice — the page wrote "City, State, PIN" and the country in English itself (localization/street.py).
		"address_lines": street.get_address_lines(order["shipping_address"])
		if order.get("shipping_address")
		else [],
		"is_terminal": badge["key"] in ("cancelled", "returned"),
		"badge": badge,
		"hero_headline": hero_headline,
		"hero_subline": hero_subline,
		"stepper": [] if no_delivery else stepper,  # //// Neoffice
		"owes_no_delivery": no_delivery,  # //// Neoffice
		"only_cards": no_delivery and has_only_cards(order),  # //// Neoffice — no delivery line, no address
		"hold_alert": held_packages[0] if held_packages else None,
		"hold_is_address": hold_is_address,
		"packages": packages,
		"unfulfilled_items": unfulfilled_items,
		"unfulfilled_count_label": format_item_count(unfulfilled_qty_total),
		"cancelled_items": cancelled_items,
		"cancelled_count_label": format_item_count(cancelled_qty_total),
		"discount_rows": discount_rows,
		"total_amount": total_amount,
		"payment_summary": payment_summary,
		"delivery_option": delivery_option,
		"recipient_name": recipient_name,
		"invoice_url": invoice_url,
		# //// Neoffice — a transfer order is paid from the order itself (commera_b2b).
		"order_to_pay_url": get_order_to_pay_url(so_doc) if is_owner and not order["is_cancelled"] else None,
		"can_cancel": can_cancel,
		"cancel_notice": cancel_notice,
		"can_return": can_return,
		"returnable_items": returnable_items,
		"has_return_tax_adjustment": has_return_tax_adjustment,
		"return_info": return_info,
		"support": _get_support_contact(order_name),
		"cancelled_on_label": cancelled_on_label,
	}


# //// Neoffice — "Paid by TWINT on 16 December": the day of the last receipt.
def get_paid_day(allocated) -> str:
	dates = [getdate(row["entry"].posting_date) for row in (allocated.payments if allocated else [])]
	if not dates:
		return ""
	day, formatter = max(dates), Formatter.current()
	return formatter.day(day, long=True) if day.year == getdate().year else formatter.date(day, "long")


def _build_hero_copy(
	order: dict,
	badge: dict,
	sig: dict,
	packages: list[dict],
	unfulfilled_items: list[dict],
	payment_summary: dict,
	return_info: dict,
	can_cancel: bool,
	cancelled_on_label: str = "",
) -> tuple[str, str]:
	key = badge["key"]
	currency = order["currency"]

	if key == "on_hold":
		return (
			_("Fulfilment paused"),
			_("We'll resume packing as soon as your delivery address is confirmed"),
		)
	if key == "cancelled":
		date_clause = (
			_("Cancelled {0}").format(cancelled_on_label) if cancelled_on_label else _("Order cancelled")
		)
		p_key = payment_summary["state_key"]
		if p_key == "refunded":
			return (
				date_clause,
				_("Refund of {0} has been issued").format(
					format_money_plain(payment_summary["refunded_amount"], currency)
				),
			)
		if p_key == "partially_refunded":
			return (
				date_clause,
				_("{0} refunded so far").format(
					format_money_plain(payment_summary["refunded_amount"], currency)
				),
			)
		if p_key in ("paid", "partially_paid"):
			return (date_clause, _("Your refund is being processed"))
		return (date_clause, _("This order was cancelled before shipment"))
	if key == "returned":
		if payment_summary["state_key"] == "refunded":
			amount_str = format_money_plain(payment_summary["refunded_amount"], currency)
			if payment_summary["refunded_on_label"]:
				subline = _("{0} refunded on {1}").format(amount_str, payment_summary["refunded_on_label"])
			else:
				subline = _("{0} refunded").format(amount_str)
			return (_("Order returned and refunded"), subline)
		return (_("Order returned"), _("Your returned items have been received"))
	if key == "delivered":
		delivered_phrase = format_day_label(
			sig.get("delivered_at"), lowercase_relative=True, include_year=True, with_on_prefix=True
		)
		headline = (
			_("Delivered {0}").format(delivered_phrase)
			if delivered_phrase
			else _("Your order has been delivered")
		)
		if return_info.get("can_return") and return_info.get("return_headline"):
			return headline, return_info["return_headline"]
		return headline, _("All items in this order have been delivered")
	if key in ("partly_delivered", "partly_fulfilled"):
		delivered_n = sig.get("delivered_count", 0)
		shipped_n = sig.get("shipped_count", 0)
		if unfulfilled_items:
			headline = _("Your order is arriving separately")
		elif len(packages) > 1:
			headline = _("Your order is arriving in {0} packages").format(len(packages))
		else:
			headline = _("Part of your order has shipped")
		bits = []
		if delivered_n:
			bits.append(
				_("1 package delivered")
				if delivered_n == 1
				else _("{0} packages delivered").format(delivered_n)
			)
		if shipped_n:
			bits.append(_("1 in transit") if shipped_n == 1 else _("{0} in transit").format(shipped_n))
		if unfulfilled_items:
			unfulfilled_qty = int(sum(flt(i["qty"]) for i in unfulfilled_items))
			bits.append(
				_("1 unit awaiting shipment")
				if unfulfilled_qty == 1
				else _("{0} units awaiting shipment").format(unfulfilled_qty)
			)
		return headline, " · ".join(bits)
	if key == "out_for_delivery":
		courier = packages[0]["tracking"]["courier"] if packages and packages[0].get("tracking") else ""
		latest_msg = (
			cstr(packages[0]["latest_event"].get("message") or "")
			if packages and packages[0].get("latest_event")
			else ""
		)
		eta_match = re.search(r"(expected\b[^.]+)", latest_msg, re.IGNORECASE)
		eta_text = eta_match.group(1).strip() if eta_match else ""
		if eta_text and packages and packages[0].get("latest_event"):
			# Avoid repeating the promoted ETA verbatim in the latest scan headline right below.
			cleaned = re.sub(
				r"\s*[\u2014\u2013-]\s*expected\b[^.]+", "", latest_msg, flags=re.IGNORECASE
			).strip()
			if cleaned:
				packages[0]["latest_event"]["message"] = cleaned
		# Avoid repeating "today" right underneath the "Arriving today" headline.
		eta_display = re.sub(r"\btoday\s+", "", eta_text, flags=re.IGNORECASE).strip() if eta_text else ""
		if courier and eta_display:
			sub = _("{0} · {1}").format(courier, eta_display)
		elif courier:
			sub = _("{0} · heading to your address").format(courier)
		elif eta_display:
			sub = eta_display[0].upper() + eta_display[1:]
		else:
			sub = _("Out with the courier")
		return _("Arriving today"), sub
	if key == "shipped":
		return _("Your order is on the way"), ""
	if key in ("packed", "delivery_note_drafted"):
		return (
			_("Preparing to ship"),
			_("Packing your items — tracking details will follow once dispatched"),
		)
	if key == "to_fulfil":
		placed_day = format_day_label(order.get("placed_on"))
		confirmed_prefix = _("Confirmed {0}").format(placed_day) if placed_day else _("Confirmed")
		sub = (
			_("{0} · You can still cancel before it ships").format(confirmed_prefix)
			if can_cancel
			else confirmed_prefix
		)
		return _("Preparing to ship"), sub
	if key == "confirmation_pending":
		sub = (
			_("We'll confirm your order shortly · You can cancel anytime before it ships")
			if can_cancel
			else _("We've received your order and will confirm it shortly")
		)
		return _("Order placed"), sub
	return badge["label"], ""
