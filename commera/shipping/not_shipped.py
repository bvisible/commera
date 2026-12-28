# //// Neoffice — added file (no upstream equivalent). What its buyer gets without a parcel.
"""Gift cards, sent by email, and what another app hands over itself: a course opens in an account, a class is given in a room.
Hook commera_items_not_shipped: function(item_codes) -> {item_code: how its buyer gets it, one sentence, "" to say nothing}."""

import frappe
from frappe import _


def get_items_not_shipped(item_codes) -> dict[str, str]:
	"""{item: how its buyer gets it} of those no parcel carries."""
	from commera.commera_loyalty.sales import get_card_items  # it reads carts, which read this

	codes = {code for code in item_codes if code}
	cards = get_card_items() & codes if codes else set()
	said = _("The code of the gift card comes to you by email as soon as the order is paid.") if cards else ""
	return {**dict.fromkeys(cards, said), **get_items_handed_over(codes - cards)}


def get_items_handed_over(codes: set[str]) -> dict[str, str]:
	handed = {}
	for path in frappe.get_hooks("commera_items_not_shipped") if codes else []:
		handed.update(frappe.get_attr(path)(sorted(codes)) or {})
	if not handed:
		return {}
	# A book sold with its course keeps a stock: the delivery note is what takes it out.
	stocked = frappe.get_all("Item", {"name": ["in", [*handed]], "is_stock_item": 1}, pluck="name")
	return {code: said for code, said in handed.items() if code in codes and code not in stocked}


def say_how_it_comes(item_codes) -> str:
	"""How the buyer of what is not shipped gets it: a sentence for each way, "" where nobody has one to say."""
	return " ".join(dict.fromkeys(said for said in get_items_not_shipped(item_codes).values() if said))
