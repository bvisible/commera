# //// Neoffice — added file (no upstream equivalent). The gift card at the amount a shopper writes (commera_loyalty).
from typing import TypedDict

import frappe
from frappe import _
from frappe.utils.data import flt

from commera.api.storefront import rate_limited_guest_api
from commera.commera_loyalty.card_look import draw_gift_card_frames
from commera.commera_loyalty.product import get_gift_card_offer


class GiftCardFrame(TypedDict):
	amount: float
	title: str
	drawing: str
	words: str


@rate_limited_guest_api("GET", limit=300, seconds=60)
def get_frame(amount: float, currency: str | None = None) -> GiftCardFrame:
	"""The parts of the card that change with its amount, for an amount the shop sells a card of."""
	offer = get_gift_card_offer()
	amount = flt(amount, 2)
	if not offer or not offer["allow_custom"] or not offer["min"] <= amount <= offer["max"]:
		frappe.throw(_("This gift card amount is not available."))
	known = currency and frappe.db.exists("Currency", currency, cache=True)
	return draw_gift_card_frames([amount], currency if known else None)[0]
