# //// Neoffice — added file (no upstream equivalent): what an order's page draws of its returns.
"""The way into a return and the card of each request, step by step. The rules: commera/orders/return_requests.py."""

from frappe import _, _lt
from frappe.utils import cstr, flt, getdate

from commera.account_papers import INVOICE, get_pdf_url, may_read_paper
from commera.commera_b2b.offline import get_method_name
from commera.localization.formatter import Formatter
from commera.orders import return_requests
from commera.orders.return_requests import (
	ACCEPTED,
	CANCELLED,
	OPEN,
	RECEIVED,
	REFUSED,
	REQUESTED,
	takes_items_in_store,
	was_closed,
)
from commera.orders.return_window import get_next_return_by, get_return_coverage

# What one date can say of the units left to return: see get_return_coverage.
WINDOW_LABELS = {
	"all": _lt("Possible until {0}"),
	"some": _lt("Some items are eligible for return until {0}"),
	"vary": _lt("First return window closes {0}"),
}
CENT = 0.005
# As the fields of a Commera Return Request write them.
EXCHANGE, SWISS_POST = "Exchange", "Swiss Post"
# The goods are back: what the state of a card says from there on (get_state).
RETURN_ENDS = ("received", "refunded", "exchanged")


def get_window_label(windows: list[dict]) -> str:
	coverage = get_return_coverage(windows)
	if not coverage:
		return ""
	return str(WINDOW_LABELS[coverage]).format(say_day(get_next_return_by(windows)))


def build_return_cards(order: dict) -> list[dict]:
	"""One card per request, the newest first. One the buyer took back is over: it leaves the page."""
	titles = {cstr(item["item_code"]): item["title"] for item in order["items"]}
	return [
		describe_request(request, titles, order["currency"])
		for request in return_requests.read_requests([order["name"]])
		if request.status != CANCELLED
	]


def describe_request(request, titles: dict, currency: str) -> dict:
	money, exchange = request.money, read_exchange(request)
	is_refunded = not exchange and bool(money["credit_note"]) and money["refunded"] >= money["amount"] - CENT
	is_open = request.status in OPEN
	title = _("Exchange: {0}") if exchange else _("Return: {0}")
	return {
		"name": request.name,
		"item_codes": [cstr(line.item_code) for line in request.lines],
		"title": title.format(name_goods(request.lines, titles)),
		"subtitle": say_why(request, exchange),
		"state": get_state(request, exchange, is_refunded),
		"paper": read_paper(request) if request.status == ACCEPTED else None,
		"steps": get_exchange_steps(request, exchange)
		if exchange
		else get_refund_steps(request, money, is_refunded, currency),
		"answer": request.answer,
		"is_open": is_open,
		"can_cancel": is_open and not (exchange and exchange["is_under_way"]),
		"credit_note": None if exchange else describe_credit_note(money, currency),
		"exchange_order": describe_exchange_order(request, exchange),
	}


def read_exchange(request) -> dict | None:
	return request.get("exchange") if request.get("wish") == EXCHANGE else None


def read_paper(request) -> dict | None:
	"""The label or the slip to put on the parcel; the store may have none."""
	from commera.orders import return_papers

	return return_papers.describe(request)


def name_goods(lines: list, titles: dict) -> str:
	first = lines[0]
	title = titles.get(cstr(first.item_code)) or first.item_name or first.item_code
	if len(lines) > 1:
		return _("{0} and {1} more").format(title, len(lines) - 1)
	return f"{title} \u00d7 {flt(first.qty):g}" if flt(first.qty) > 1 else title


def say_why(request, exchange: dict | None) -> str:
	"""« Size M for size L »; « Damaged on arrival · the same item, new »; « Changed my mind »."""
	items = exchange["items"] if exchange else []
	if swaps := dict.fromkeys(say_swap(item) for item in items if not item["is_same"]):
		return ", ".join(swaps)
	reasons = ", ".join(dict.fromkeys(_(line.reason) for line in request.lines if line.reason))
	return " \u00b7 ".join(filter(None, (reasons, items and _("the same item, new"))))


def say_swap(item: dict) -> str:
	words = _("Size {0} for size {1}") if item.get("is_size") else _("{0} for {1}", context="An exchange")
	return words.format(item["from_label"], item["to_label"])


def get_state(request, exchange: dict | None, is_refunded: bool) -> dict:
	if is_refunded:
		return {"key": "refunded", "label": _("Refunded", context="Return")}
	if exchange and exchange["shipped_on"] and request.status == RECEIVED:
		return {"key": "exchanged", "label": _("Exchanged", context="Return")}
	if was_closed(request):
		return {"key": "refused", "label": _("Closed", context="Return")}
	labels = {
		REQUESTED: ("requested", _("Requested", context="Return")),
		ACCEPTED: ("accepted", _("To send back", context="Return")),
		REFUSED: ("refused", _("Refused", context="Return")),
		RECEIVED: ("received", _("Received", context="Return")),
	}
	key, label = labels[request.status]
	return {"key": key, "label": label}


# ---- the steps: every one to the end, those to come with no date ----


def get_refund_steps(request, money: dict, is_refunded: bool, currency: str) -> list[dict]:
	steps = get_answer_steps(request)
	if request.status == REFUSED:
		return [*steps, *get_closing_steps(request)]
	if request.status == RECEIVED:
		steps.append(make_step(_("Received at the shop"), "done", say_moment(request.received_on)))
	else:
		steps.append(get_sending_step(request))
	return [*steps, get_money_step(request, money, is_refunded, currency)]


def get_exchange_steps(request, exchange: dict) -> list[dict]:
	"""The new item leaves last, or first when the store sends it at once."""
	steps = get_answer_steps(request)
	[size, *others] = exchange["items"]
	# One size against another is named; several items, or a colour, are « the item ».
	size = size if size.get("is_size") and not size["is_same"] and not others else None
	sent = _("Size {0} sent").format(size["to_label"]) if size else _("New item sent")
	if request.status == REFUSED:
		# its order stands: the new item had left
		left = [make_step(sent, "done", say_parcel(exchange))] if exchange["order"] else []
		return [*steps, *left, *get_closing_steps(request)]
	if request.status == RECEIVED:
		label = _("Size {0} received at the shop").format(size["from_label"]) if size else None
		back = [make_step(label or _("Received at the shop"), "done", say_moment(request.received_on))]
	else:
		back = [get_sending_step(request), make_step(_("We receive the item"), "to_come")]
	is_early = exchange["leaves_at_once"] and request.status == ACCEPTED
	if exchange["shipped_on"]:
		leaving = make_step(sent, "done", say_parcel(exchange))
	else:
		is_next = is_early or request.status == RECEIVED
		leaving = make_step(_("The new item leaves for you"), "current" if is_next else "to_come")
	return [*steps, leaving, *back] if is_early else [*steps, *back, leaving]


def get_answer_steps(request) -> list[dict]:
	"""What was asked, and what the store said. A refusal ends the walk where it stands."""
	steps = [make_step(_("Request sent"), "done", say_moment(request.creation))]
	if request.status == REQUESTED:
		steps.append(make_step(_("The shop answers you"), "current", _("Within one working day")))
	elif was_closed(request):
		# the day it was accepted is no longer known: the store has answered again since
		steps.append(make_step(_("Accepted", context="Step of a return"), "done"))
	elif request.status == REFUSED:
		steps.append(
			make_step(_("Refused", context="Step of a return"), "done", say_moment(request.answered_on))
		)
	elif request.answered_on:
		steps.append(
			make_step(_("Accepted", context="Step of a return"), "done", say_moment(request.answered_on))
		)
	return steps


def get_closing_steps(request) -> list[dict]:
	if not was_closed(request):
		return []
	return [make_step(_("Closed by the shop"), "done", say_moment(request.answered_on))]


def say_the_way_back(request) -> str:
	if request.get("label_kind") == SWISS_POST:
		return _("Drop the parcel at Swiss Post")
	return _("You bring or send the item back") if takes_items_in_store() else _("You send the item back")


def get_sending_step(request) -> dict:
	label = say_the_way_back(request)
	if request.status != ACCEPTED:
		return make_step(label, "to_come")
	last_day = request.get("send_back_by")
	return make_step(label, "current", _("Until {0}").format(say_day(last_day)) if last_day else "")


def say_parcel(exchange: dict) -> str:
	if exchange["delivered_on"]:
		return _("Delivered on {0}").format(say_day(exchange["delivered_on"], short_year=True))
	return say_day(exchange["shipped_on"], short_year=True)


def get_money_step(request, money: dict, is_refunded: bool, currency: str) -> dict:
	amount = say_money(money["amount"], currency)
	if is_refunded:
		return make_step(_("{0} refunded").format(amount), "done", say_refund(money))
	if money.get("settled"):
		return make_step(_("{0} deducted from what you owe").format(amount), "done")
	if money.get("kept"):
		return make_step(_("{0} kept as credit for you").format(amount), "done")
	return make_step(_("Refund"), "current" if request.status == RECEIVED else "to_come", amount)


def say_refund(money: dict) -> str:
	day = say_day(money["refunded_on"], short_year=True)
	if not money["method"]:
		return _("On {0}").format(day)
	return _("By {0}, on {1}").format(get_method_name(money["method"]), day)


def describe_exchange_order(request, exchange: dict | None) -> dict | None:
	"""The order of the new item, once the first is back or the new one is on its way."""
	if not exchange or not exchange["url"]:
		return None
	if request.status in OPEN and not exchange["shipped_on"]:
		return None
	if exchange["due"] >= CENT:
		detail = _("The order of your exchange, now to pay")
	elif request.status == REFUSED:
		detail = _("The order of your exchange")
	else:
		detail = _("The order of your exchange, nothing to pay")
	return {"name": exchange["order"], "url": exchange["url"], "detail": detail}


def describe_credit_note(money: dict, currency: str) -> dict | None:
	name = money["credit_note"]
	if not name or not may_read_paper(INVOICE, name):
		return None
	return {"name": name, "amount": say_money(money["amount"], currency), "url": get_pdf_url(INVOICE, name)}


def make_step(label: str, state: str, detail: str = "") -> dict:
	return {"label": label, "state": state, "detail": detail}


def say_money(amount: float, currency: str) -> str:
	return Formatter.current().money_text(amount, currency)


def say_day(value, *, short_year: bool = False) -> str:
	"""`17 janvier 2027`, and `26 décembre` where the year goes without saying."""
	if not value:
		return ""
	formatter, day = Formatter.current(), getdate(value)
	if short_year and day.year == getdate().year:
		return formatter.day(day, long=True)
	return formatter.date(day, "long")


def say_moment(value) -> str:
	if not value:
		return ""
	formatter = Formatter.current()
	return f"{say_day(value, short_year=True)}, {formatter.time(value)}"
