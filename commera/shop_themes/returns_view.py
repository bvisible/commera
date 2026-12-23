# //// Neoffice — added file (no upstream equivalent): what an order's page draws of its returns.
"""The card « Return an item » and the card of each request, step by step. The rules: commera/orders/return_requests.py."""

from frappe import _, _lt
from frappe.utils import cstr, flt, getdate

from commera.account_papers import INVOICE, get_pdf_url, may_read_paper
from commera.localization.formatter import Formatter
from commera.orders import return_requests
from commera.orders.return_requests import ACCEPTED, CANCELLED, OPEN, RECEIVED, REFUSED, REQUESTED
from commera.orders.return_window import get_next_return_by, get_return_coverage

# What one date can say of the units left to return: see get_return_coverage.
WINDOW_LABELS = {
	"all": _lt("Possible until {0}"),
	"some": _lt("Some items are eligible for return until {0}"),
	"vary": _lt("First return window closes {0}"),
}
CENT = 0.005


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
	money = request.money
	is_refunded = bool(money["credit_note"]) and money["refunded"] >= money["amount"] - CENT
	return {
		"name": request.name,
		"item_codes": [cstr(line.item_code) for line in request.lines],
		"title": _("Return: {0}").format(name_goods(request.lines, titles)),
		"state": get_state(request, money, is_refunded),
		"steps": get_steps(request, money, is_refunded, currency),
		"answer": request.answer,
		"can_cancel": request.status in OPEN,
		"credit_note": describe_credit_note(money, currency),
	}


def name_goods(lines: list, titles: dict) -> str:
	first = lines[0]
	title = titles.get(cstr(first.item_code)) or first.item_name or first.item_code
	if len(lines) > 1:
		return _("{0} and {1} more").format(title, len(lines) - 1)
	return f"{title} \u00d7 {flt(first.qty):g}" if flt(first.qty) > 1 else title


def get_state(request, money: dict, is_refunded: bool) -> dict:
	if is_refunded:
		return {"key": "refunded", "label": _("Refunded", context="Return")}
	labels = {
		REQUESTED: ("requested", _("Requested", context="Return")),
		ACCEPTED: ("accepted", _("Accepted", context="Return")),
		REFUSED: ("refused", _("Refused", context="Return")),
		RECEIVED: ("received", _("Received", context="Return")),
	}
	key, label = labels[request.status]
	return {"key": key, "label": label}


def get_steps(request, money: dict, is_refunded: bool, currency: str) -> list[dict]:
	"""Every step to the end, the ones to come with no date. A refusal ends the walk where it stands."""
	steps = [make_step(_("Request sent"), "done", say_moment(request.creation))]
	if request.status == REFUSED:
		return [*steps, make_step(_("Refused", context="Return"), "done", say_moment(request.answered_on))]
	if request.status == REQUESTED:
		steps.append(make_step(_("The shop answers you"), "current", _("Within one working day")))
	elif request.answered_on:
		steps.append(make_step(_("Accepted", context="Return"), "done", say_moment(request.answered_on)))
	if request.status == RECEIVED:
		steps.append(make_step(_("Received at the shop"), "done", say_moment(request.received_on)))
	else:
		steps.append(
			make_step(
				_("You bring or send the item back"), "current" if request.status == ACCEPTED else "to_come"
			)
		)
	return [*steps, get_money_step(request, money, is_refunded, currency)]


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
	return _("By {0}, on {1}").format(_(money["method"]), day)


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
