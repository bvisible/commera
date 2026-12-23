# //// Neoffice — added file (no upstream equivalent). The amount a shopper chooses for the shop's gift card.
"""The card item sells for the amount chosen on its page, kept on the cart line as `gift_card_amount`.

The card later holds what was paid for it (sales.py), never what the line claims: the amount only sets the price.
"""

import erpnext
import frappe
from frappe import _
from frappe.utils.data import cint, flt

from commera.commera_loyalty.sales import get_card_item, get_value

ATTRIBUTE = "gift_card_amount"


def get_gift_card_offer() -> dict | None:
	"""The card the shop sells: its item and the amounts it offers."""
	item = get_card_item()
	if not item:
		return None
	settings = frappe.get_cached_doc("Commera Gift Card Settings")
	smallest, largest = settings.get_limits()
	amounts = sorted(set(settings.get_amounts()))
	return {
		"item_code": item,
		"amounts": amounts,
		# The page opens on the second amount of a list, on the only one, or on none where the shopper writes it.
		"start": amounts[min(1, len(amounts) - 1)] if amounts else None,
		"allow_custom": bool(cint(settings.allow_custom_amount)),
		"min": smallest,
		"max": largest,
	}


def get_gift_card_offer_of(product) -> dict | None:
	"""The offer, on the page of the card itself; None on any other product's."""
	offer = get_gift_card_offer() if product else None
	return offer if offer and any(size["id"] == offer["item_code"] for size in product["variants"]) else None


def get_currency_refusal() -> str | None:
	"""A card holds the company's money and pays nothing else: a market in another currency does not sell it."""
	from commera.commera_loyalty.points import get_cart_company
	from commera.localization.market_prices import MarketPrices

	currency = erpnext.get_company_currency(get_cart_company())
	if MarketPrices.current().currency == currency:
		return None
	return _("The gift card is sold in {0} only.").format(currency)


def get_gift_card_url() -> str | None:
	"""The page that sells the shop's gift card, None while it has none."""
	from commera.sdk.format import product_url
	from commera.sdk.lines import LineProducts

	offer = get_gift_card_offer()
	if not offer:
		return None
	item_code = offer["item_code"]
	handle = LineProducts([item_code]).get_cart_products().get(item_code, {}).get("handle")
	return product_url(handle) if handle else None


def get_chosen_amount(attributes) -> float:
	attributes = frappe.parse_json(attributes or "{}")
	return flt(attributes.get(ATTRIBUTE), 2) if isinstance(attributes, dict) else 0.0


def get_chosen_amounts(rows) -> dict[float, int]:
	"""How many cards of each amount the lines of a cart, or of its quotation, hold."""
	item, amounts = get_card_item(), {}
	for row in rows:
		if item and row.item_code == item:
			amount = get_chosen_amount(row.get("attributes") or row.get("custom_line_attributes"))
			amounts[amount] = amounts.get(amount, 0) + cint(row.qty)
	return amounts


def check_card_line(item_code: str, attributes):
	"""A new cart line of the card names an amount the shop offers."""
	offer = get_gift_card_offer()
	if not offer or item_code != offer["item_code"]:
		return
	if refusal := get_currency_refusal():
		frappe.throw(refusal)
	amount = get_chosen_amount(attributes)
	if amount <= 0:
		frappe.throw(_("Choose the amount of the gift card on its page."))
	if amount in offer["amounts"]:
		return
	if not offer["allow_custom"]:
		frappe.throw(_("This gift card amount is not available."))
	if not offer["min"] <= amount <= offer["max"]:
		frappe.throw(say_limits(offer))


def say_limits(offer: dict) -> str:
	from commera.commera_loyalty.points import say_money

	return _("Choose an amount between {0} and {1}.").format(say_money(offer["min"]), say_money(offer["max"]))


def price_gift_card_lines(quotation):
	"""Called before the cart's lines are priced: a price already set is kept by ERPNext. The amount was checked when
	the card went into the cart: one the shop stopped offering since is still paid for in full, and kept."""
	item = get_card_item()
	for row in quotation.items:
		if (
			item
			and row.item_code == item
			and (amount := get_chosen_amount(row.get("custom_line_attributes"))) > 0
		):
			row.price_list_rate = amount
			row.rate = amount


def get_unsold_cards(lines) -> set[str]:
	"""The card's item where a line of the cart cannot be ordered here: in another currency, or without an amount."""
	item = get_card_item()
	cards = [row for row in lines if item and row.item_code == item]
	if cards and (get_currency_refusal() or any(get_chosen_amount(row.attributes) <= 0 for row in cards)):
		return {item}
	return set()


def add_card_worths(lines: list[dict], rows: dict, doc):
	"""What each card of a cart or an order will hold (sales.py): a code on the whole order lowers it with its price.
	`rows` maps a line to its row of `doc`, or of the one that prices the lines left aside, without any discount."""
	item = get_card_item()
	for line in lines:
		if item and line["item_code"] == item and (row := rows.get(line["line_id"])):
			counted = doc is not None and any(row is other for other in doc.items)
			line["gift_card_worth"] = get_value(doc, row) if counted else abs(flt(row.base_rate, 2))
