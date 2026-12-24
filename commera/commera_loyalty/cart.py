# //// Neoffice — added file (no upstream equivalent). A gift card on a cart of the shop.
"""The card takes its part off the total of the cart, tax included, after the discount codes and the loyalty points.

It goes into `discount_amount`; `custom_gift_card_discount` remembers what was added there, so every new pricing
takes it out first, and `custom_gift_card_amount` says what the card takes off the total.
"""

import frappe
from frappe import _
from frappe.utils.data import cint, flt

from commera.commera_loyalty import ledger, points

CARD = "custom_gift_card"
TAKEN = "custom_gift_card_amount"
ADDED = "custom_gift_card_discount"


def remove_gift_card(doc, method=None):
	if doc.docstatus != 0 or doc.doctype != "Quotation":
		return
	if flt(doc.get(ADDED)):
		doc.discount_amount = max(flt(doc.discount_amount) - flt(doc.get(ADDED)), 0)
	doc.set(ADDED, 0)
	doc.set(TAKEN, 0)


def apply_gift_card(doc) -> bool:
	"""Called at the end of the cart's pricing (discounts/pricing.py), for the saved cart and its preview."""
	if doc.doctype != "Quotation" or not doc.get(CARD):
		return False
	card = ledger.read_card(doc.get(CARD))
	if not card or ledger.refusal(card):
		doc.set(CARD, None)
		return False
	if get_currency_refusal(doc):
		return False  # kept on the cart: a visitor who switches back pays with it
	doc.calculate_taxes_and_totals()
	before = flt(doc.grand_total, doc.precision("grand_total"))
	balance = flt(card.get(ledger.BALANCE), 2)
	if before <= 0:
		return False
	added = take_off(doc, min(balance, before), before, balance)
	doc.set(ADDED, added)
	doc.set(TAKEN, flt(before - flt(doc.grand_total), 2))
	doc.flags._commera_totals_calculated = True
	return True


def get_currency_refusal(doc) -> str | None:
	"""A card holds the company's money: it pays nothing of a cart in another currency."""
	currency = frappe.get_cached_value("Company", doc.company, "default_currency")
	if doc.get("currency") and doc.currency != currency:
		return _("A gift card pays in {0} only.").format(currency)
	return None


def take_off(doc, wanted: float, before: float, balance: float) -> float:
	"""Lower the total by `wanted`. Returns what went into `discount_amount`."""
	existing = flt(doc.discount_amount)

	def compute(added: float):
		# Known before the totals: the delivery rule must not take the card for a discount (shipping/shown_total.py).
		doc.set(ADDED, added)
		# Rounded: ERPNext refuses a discount a billionth above the total.
		doc.discount_amount = flt(existing + added, doc.precision("discount_amount"))
		doc.calculate_taxes_and_totals()

	doc.additional_discount_percentage = 0
	if not existing or doc.apply_discount_on != "Net Total":
		doc.apply_discount_on = "Grand Total"
		compute(wanted)
		return wanted
	# A discount of the net total is already there: the card's part is brought to net terms. The points are off
	# `before` and not off the net.
	ratio = flt(doc.net_total) / (before + points.get_value_on(doc))
	added = max(flt(wanted * ratio, 2), 0.01)  # the code may have paid the goods whole: the delivery is left
	compute(added)
	# A delivery bears nothing of a net discount: what a franc of it took off is read, then counted on.
	for _attempt in range(5):
		lowered = flt(before - flt(doc.grand_total), 2)
		step = flt((wanted - lowered) * added / lowered, 2) if lowered > 0 else 0
		if not step:
			break
		added = flt(added + step, 2)
		compute(added)
	while (before - flt(doc.grand_total) > balance + 0.001 or flt(doc.grand_total) < 0) and added > 0:
		added = flt(added - 0.01, 2)
		compute(added)
	return added


def apply_card_code(cart, code: str) -> bool:
	"""The cart's code field takes a gift card too. False for a code that is no card."""
	card = ledger.get_card(code)
	if not card:
		return False
	from commera.discounts.shop_discount import DiscountCodeError

	if reason := ledger.refusal(card):
		frappe.throw(reason, DiscountCodeError)
	cart.set(CARD, card.name)
	return True


def drop_card_code(cart, code: str) -> bool:
	card = ledger.read_card(cart.get(CARD))
	shown = card and (card.coupon_code, ledger.masked(card.coupon_code))
	if not shown or (code or "").strip().upper() not in {value.upper() for value in shown}:
		return False
	cart.set(CARD, None)
	return True


def get_card_states(cart, quotation) -> list[dict]:
	"""The card of the cart, listed with its codes: applied, or why it no longer pays."""
	card = ledger.read_card(cart.get(CARD))
	if not card:
		return []
	reason = ledger.refusal(card) or get_currency_refusal(quotation)
	return [
		{
			"code": ledger.masked(card.coupon_code),
			"title": get_label(card.coupon_code),
			"kind": "gift_card",  # the page draws it, and says what is left on it
			"drawing": draw_held_card(card),
			"discount_class": "Order",
			"applied": not reason,
			"reason": reason,
			"removed": False,
		}
	]


def get_label(code: str | None) -> str:
	return " ".join(part for part in (_("Gift Card"), ledger.masked(code)) if part)


def draw_held_card(card) -> str:
	from commera.commera_loyalty.account import get_worth
	from commera.commera_loyalty.card_look import draw_gift_card

	return draw_gift_card(get_worth(card), small=True)


def takes_gift_cards() -> bool:
	"""The shop sells a card, or one is still to be honoured: the field of the codes then names it."""
	from commera.commera_loyalty.sales import get_card_item

	return bool(get_card_item()) or (
		ledger.has_cards() and bool(frappe.db.exists("Coupon Code", {ledger.BALANCE: [">", 0]}))
	)


def get_gift_card_rows(doc) -> list[dict]:
	"""The card's line of a summary, so that it does not show as an unnamed discount. On a cart, `left` is what the
	card will still hold."""
	amount = flt(doc.get(ADDED), 2)
	if amount <= 0:
		return []
	code = frappe.db.get_value("Coupon Code", doc.get(CARD), "coupon_code", cache=True)
	row = {"label": get_label(code), "amount": amount, "kind": "gift_card"}
	if doc.get("doctype") == "Quotation" and (card := ledger.read_card(doc.get(CARD))):
		row["left"] = max(flt(flt(card.get(ledger.BALANCE)) - flt(doc.get(TAKEN)), 2), 0)
	return [row]


def is_paid_by_gift_card(quotation) -> bool:
	"""Nothing left to charge once the card took its part."""
	if not quotation.get(CARD) or flt(quotation.get(TAKEN)) <= 0:
		return False
	disabled = cint(quotation.is_rounded_total_disabled())
	return flt(quotation.grand_total if disabled else quotation.rounded_total, 2) <= 0
