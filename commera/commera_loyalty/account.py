# //// Neoffice — added file (no upstream equivalent). "Gift cards" in the shopper's account.
"""The cards of the signed-in shopper's customer, with what is left on each."""

import frappe
from frappe.utils.data import flt

from commera.commera_loyalty import ledger
from commera.core import get_cached_portal_customer


def get_my_gift_cards() -> list[dict]:
	if frappe.session.user == "Guest" or not ledger.has_cards():
		return []
	customer = get_cached_portal_customer(frappe.session.user)
	if not customer:
		return []
	names = frappe.get_all(
		"Coupon Code", filters={"customer": customer}, pluck="name", order_by="creation desc"
	)
	cards = [card for card in (ledger.read_card(name) for name in names) if card]
	return [
		{
			"code": card.coupon_code,
			"balance": flt(card[ledger.BALANCE], 2),
			"valid_upto": card.valid_upto,
			"reason": ledger.refusal(card),
		}
		for card in cards
	]
