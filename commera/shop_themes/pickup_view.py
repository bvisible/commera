# //// Neoffice — added file (no upstream equivalent).
"""What a buyer reads of an order they collect in store: prepared, ready, collected; never packed, shipped, delivered."""

from frappe import _
from frappe.utils.data import cstr, flt, now_datetime

from commera.commera_b2b.offline import PICKUP
from commera.localization.formatter import Formatter
from commera.pickup_places import describe_place

READY = "ready_for_pickup"
# Where the order stands once there is nothing left to come for: the place is told at the foot of the page only.
OVER = frozenset({"delivered", "partially_returned", "returned", "refunded", "cancelled"})
UNPAID_STATES = ("at_pickup", "partially_paid")
# Said in upstream's words, whatever way the order is handed over.
UPSTREAM_BADGES = ("cancelled", "returned", "refunded", "on_hold")


def is_pickup_stage(stage: dict | None) -> bool:
	return bool(stage and stage.get("pickup"))


def describe_badge(stage: dict) -> dict:
	"""The merchant's stage (lifecycle.describe_pickup_state) in the buyer's words."""
	key = stage["key"]
	if key == "delivery_note_drafted":
		return {"key": READY, "label": _("Ready for pickup", context="Store pickup")}
	words = {
		"confirmation_pending": _("Order placed"),
		"awaiting_payment": _("Payment pending"),
		"to_fulfil": _("Being prepared"),
	}
	return {"key": key, "label": words.get(key) or stage["label"]}


def describe_stage(stage: dict, told: dict) -> dict | None:
	"""The badge upstream has no word for (`told` is upstream's): nothing is packed or shipped of an order collected in
	store, and what was never delivered is "Completed" (lifecycle.describe_state)."""
	if told["key"] in UPSTREAM_BADGES or told["key"].startswith("gift_card_"):
		return None
	if is_pickup_stage(stage):
		return describe_badge(stage)
	return {"key": "delivered", "label": stage["label"]} if stage["key"] == "delivered" else None


def get_place(warehouse: str | None) -> dict | None:
	"""Where to come; the name alone when the place is gone."""
	if not warehouse:
		return None
	place = describe_place(warehouse)
	return place or {
		"title": cstr(warehouse),
		"lines": [],
		"phone": "",
		"directions_url": None,
		"hours": None,
	}


def get_due_in_store(payment_mode: str | None, state_key: str, total: float, paid: float) -> float:
	if payment_mode != PICKUP or state_key not in UNPAID_STATES:
		return 0.0
	return max(flt(total) - flt(paid), 0.0)


def get_next_step(key: str, due_text: str) -> str:
	"""The line of the list of the orders."""
	if key == READY:
		return (
			_("Waiting for you · {0} to pay in store").format(due_text)
			if due_text
			else _("Waiting for you", context="Store pickup")
		)
	return {
		"confirmation_pending": _("Awaiting store confirmation"),
		"awaiting_payment": _("Prepared once it is paid"),
		"to_fulfil": _("We will email you as soon as it is ready"),
		"partly_fulfilled": _("The rest is still to collect"),
	}.get(key, "")


def write_headline(key: str, since: str, collected_on: str, return_line: str, can_cancel: bool) -> tuple:
	"""The title of the order's page and the line under it, or None where the page's own words hold."""
	if key == READY:
		return _("Ready for pickup", context="Store pickup"), _("Since {0}").format(since) if since else ""
	if key == "delivered":
		return _("Collected {0}", context="Store pickup").format(collected_on) if collected_on else _(
			"Collected", context="Store pickup"
		), return_line
	if key == "partly_fulfilled":
		return _("Part of your order is collected"), _("We will email you when the rest is ready")
	if key == "awaiting_payment":
		return _("We are waiting for your payment"), _("Your order is prepared once it is paid")
	if key == "confirmation_pending":
		return _("Order placed"), _("We will confirm it shortly")
	if key == "to_fulfil":
		wait = _("We will email you as soon as it is ready")
		return _("Your order is being prepared"), (
			f"{wait} · {_('You can still cancel it')}" if can_cancel else wait
		)
	return None


def build_steps(key: str, dates: dict[str, tuple[str, str]]) -> list[dict]:
	"""Confirmed, ready, collected. `dates`: {step: (short, full)}, for those that have one."""
	at = {"confirmation_pending": 0, READY: 1, "partly_fulfilled": 1}.get(key, 0)
	done = 3 if key in ("delivered", "partially_returned") else at
	steps = (
		(
			"placed",
			_("Order placed") if key == "confirmation_pending" else _("Confirmed", context="Store pickup"),
		),
		("ready", _("Ready", context="Store pickup")),
		("collected", _("Collected", context="Store pickup")),
	)
	built = []
	for index, (step, label) in enumerate(steps):
		state = "done" if index < done else "current" if index == at else "upcoming"
		if key == "partly_fulfilled" and step == "ready":
			state = "partial"
		short, full = dates.get(step) or ("", "")
		built.append(
			{
				"key": step,
				"label": label,
				"sublabel": "",
				"state": state,
				"sr_state": {
					"done": _("Completed"),
					"partial": _("Partly completed"),
					"current": _("Current step"),
					"upcoming": _("Upcoming"),
				}[state],
				"date": short if state != "upcoming" else "",
				"full_date": full if state != "upcoming" else "",
			}
		)
	return built


def describe_visit(key: str, place: dict | None, due: float) -> dict:
	"""What the card at the head of the page says of the place: until when it is open today, then its next day."""
	hours = (place or {}).get("hours") or {}
	later = [f"{day['day']} {day['text']}" for day in (hours.get("next_days") or [])[1:]]
	later += [_("closed {0}").format(day) for day in hours.get("closures") or []]
	return {
		"place": place,
		"shows_place": bool(place) and key not in OVER,
		"is_ready": key == READY,
		"is_open": bool(hours.get("is_open")),
		"now": hours.get("now") or "",
		"later": " · ".join(later),
		"due": due,
	}


def tell_visit(
	order, key, place, due, collected_on, return_line, can_cancel, told: tuple
) -> tuple[dict, tuple]:
	"""(what the page says of the visit, its title, line and steps): those of `told` where this order has none of its own."""
	from commera.orders.shopper_view import labels, stepper  # order_detail imports this file

	headline, subline, steps = told
	since = order["stage"].get("since")
	ready = (
		f"{labels.format_day_label(since, lowercase_relative=True)}, {labels.format_time_label(since)}"
		if since
		else ""
	)
	collected = labels.format_day_label(
		collected_on, lowercase_relative=True, include_year=True, with_on_prefix=True
	)
	headline, subline = write_headline(key, ready, collected, return_line or "", can_cancel) or (
		headline,
		subline,
	)
	if key == "returned" and steps:
		steps[0]["label"] = _("Collected", context="Store pickup")
	elif key not in ("cancelled", "refunded", "on_hold"):
		dates = {"placed": order["placed_on"], "ready": since, "collected": collected_on}
		written = {
			step: stepper.format_stepper_timestamp(value, now_datetime(), show_time_today=step != "placed")
			for step, value in dates.items()
			if value
		}
		steps = build_steps(key, written)
	return describe_visit(key, place, due), (headline, subline, steps)


def write_note_headline(state: str, collected_on) -> str:
	"""A delivery note of the order: what is set aside, or what was handed over."""
	if state == "on_hold":
		return _("On hold")
	if state != "delivered":
		return _("Set aside for you")
	if not collected_on:
		return _("Collected", context="Store pickup")
	return _("Collected on {0}", context="Store pickup").format(
		Formatter.current().date(collected_on, "long")
	)
