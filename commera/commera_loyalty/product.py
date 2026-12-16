# //// Neoffice — added file (no upstream equivalent). The amount a shopper chooses for the shop's gift card.
"""The card item sells for the amount chosen on its page, kept on the cart line as `gift_card_amount`.

The card later holds what was paid for it (sales.py), never what the line claims: the amount only sets the price.
"""

import frappe
from frappe import _
from frappe.utils.data import cint, flt

from commera.commera_loyalty.sales import get_card_item

ATTRIBUTE = "gift_card_amount"


def get_gift_card_offer() -> dict | None:
	"""The card the shop sells: its item and the amounts it offers."""
	item = get_card_item()
	if not item:
		return None
	settings = frappe.get_cached_doc("Commera Gift Card Settings")
	return {
		"item_code": item,
		"amounts": sorted(settings.get_amounts()),
		"allow_custom": bool(cint(settings.allow_custom_amount)),
	}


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


def check_card_line(item_code: str, attributes):
	"""A new cart line of the card names an amount the shop offers."""
	offer = get_gift_card_offer()
	if not offer or item_code != offer["item_code"]:
		return
	amount = get_chosen_amount(attributes)
	if amount <= 0:
		frappe.throw(_("Choose the amount of the gift card on its page."))
	if not (offer["allow_custom"] or amount in offer["amounts"]):
		frappe.throw(_("This gift card amount is not available."))


def price_gift_card_lines(quotation):
	"""Called before the cart's lines are priced: a price already set is kept by ERPNext."""
	offer = None
	for row in quotation.items:
		if not row.get("custom_line_attributes"):
			continue
		offer = offer or get_gift_card_offer()
		if not offer or row.item_code != offer["item_code"]:
			continue
		if amount := get_chosen_amount(row.custom_line_attributes):
			check_card_line(row.item_code, row.custom_line_attributes)
			row.price_list_rate = amount
			row.rate = amount
