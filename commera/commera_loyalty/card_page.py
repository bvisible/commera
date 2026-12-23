# //// Neoffice — added file (no upstream equivalent). What the page that sells the shop's gift card says.
"""Every line is read in the settings or in what the shop does: nothing is promised that the code does not hold."""

import frappe
from frappe import _
from frappe.utils.data import flt

from commera.commera_loyalty.card_look import draw_gift_card, draw_gift_card_frames, say_amount
from commera.commera_loyalty.cards import get_valid_months
from commera.commera_loyalty.product import add_card_worths, get_currency_refusal, get_gift_card_offer
from commera.commera_loyalty.sales import get_card_item
from commera.sdk.format import money, number


def describe_gift_card_page(product, offer: dict) -> dict:
	currency = product["currency"]
	months = get_valid_months()
	at_till = is_taken_at_till()
	return {
		"refusal": get_currency_refusal(),  # shown in place of the amounts and the button
		"introduction": get_introduction(product, at_till),
		"other_amount": say_other_amount(offer, currency),
		"limits": _("Choose an amount between {0} and {1}.").format(
			money(offer["min"], currency), money(offer["max"], currency)
		),
		"promises": [
			("mail", _("The code arrives by email as soon as it is paid")),
			("printer", _("To forward, or to print and give")),
			("clock", say_validity(months)),
			("truck", _("No delivery fee")),
		],
		"steps": [
			_("Choose an amount and pay, as for any order."),
			_(
				"The code comes to your email address, with a card to print. If you have an account, it is there too."
			),
			_("At checkout, the code goes where a discount code goes. The card pays what it can.")
			+ (" " + _("In the store, show it at the till.") if at_till else ""),
			_("What is left stays on the card, for the next purchase."),
		],
		"conditions": [
			say_validity(months) + ".",
			_("The card pays in one or several purchases, until its balance is used up."),
			_("It pays in {0} only.").format(currency),
		],
		"card": draw_gift_card(offer["start"] or 0, currency=currency, alive=True),
		"live": {
			"frames": draw_gift_card_frames([offer["start"] or 0, *offer["amounts"]], currency),
			"min": offer["min"],
			"max": offer["max"],
		},
	}


def add_card_looks(lines: list[dict]):
	"""The line of a card, in a cart or an order, shows the card itself with what it will hold (product.py)."""
	for line in lines:
		if amount := flt(line.get("gift_card_worth")):
			line["gift_card"] = {
				"drawing": draw_gift_card(amount, small=True),
				"notes": [
					_("{0}, sent by email").format(say_amount(amount)),
					say_validity(get_valid_months()),
				],
			}


def draw_card_tile(product) -> str | None:
	"""The card itself on its tile, in a list of products: the merchant's own photo comes first."""
	if product.get("image") or not product.get("item_code") or product["item_code"] != get_card_item():
		return None
	offer, price = get_gift_card_offer() or {}, flt(product.get("price"), 2)
	# Of the amount said under it, so that the drawing and the price agree.
	return draw_gift_card(price if price in offer.get("amounts", []) else offer.get("start") or 0)


def add_order_card_looks(name: str, lines: list[dict]):
	item = get_card_item()
	if item and any(line["item_code"] == item for line in lines):
		order = frappe.get_doc("Sales Order", name)
		add_card_worths(lines, {row.name: row for row in order.items}, order)
		add_card_looks(lines)


def is_taken_at_till() -> bool:
	"""The till of this site takes the shop's cards: POS Next is there, and a till is open for use."""
	return "pos_next" in frappe.get_installed_apps() and bool(
		frappe.db.exists("POS Profile", {"disabled": 0})
	)


def get_introduction(product, at_till: bool) -> str:
	own = (product.get("content") or {}).get("short_description")
	if own:
		return own
	if at_till:
		return _("Works online and in the store, in one or several purchases.")
	return _("Works in one or several purchases.")


def say_other_amount(offer: dict, currency: str) -> str:
	return _("Another amount, from {0} to {1}").format(money(offer["min"], currency), number(offer["max"], 2))


def say_validity(months: int) -> str:
	"""Years where the count is whole: "Valid for 5 years"."""
	if months <= 0:
		return _("No end date", context="Gift card")
	if months % 12:
		return _("Valid for 1 month") if months == 1 else _("Valid for {0} months").format(months)
	return _("Valid for 1 year") if months == 12 else _("Valid for {0} years").format(months // 12)
