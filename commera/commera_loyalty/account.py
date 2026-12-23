# //// Neoffice — added file (no upstream equivalent). The gift cards a buyer holds, as the pages of the shop show them.
"""In the account, after the order that bought them, and on the sheet to print. The signed-in shopper sees the cards of
his customer; an order's are read once `order_access.py` said who may, and a sheet by its own signed address."""

import hashlib
import hmac
from urllib.parse import urlencode, urljoin, urlsplit

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt, getdate, today
from frappe.utils.password import get_encryption_key

from commera import shop
from commera.commera_loyalty import ledger
from commera.commera_loyalty.card_look import draw_gift_card, get_look
from commera.commera_loyalty.points import say_money
from commera.commera_loyalty.sales import SOLD_INVOICE, SOLD_ROW, VALUE, VOIDED_BY, get_minted_item
from commera.core import get_cached_portal_customer
from commera.localization import StorefrontLanguages
from commera.order_access import get_order_email_origin
from commera.sdk.format import date, url

TILL_VALUE = "original_gift_card_amount"
PRINT_PAGE = "/account/orders/gift-card"
FEW = 4  # the cards one page draws with their pictures at full size


def get_my_gift_cards() -> list[dict]:
	"""What still pays comes first, then what is used up."""
	cards = [describe_card(card, small=True) for card in read_my_cards()]
	return sorted(cards, key=lambda card: not card["usable"])


def read_my_cards() -> list[frappe._dict]:
	return [card for name in get_my_card_names() if (card := ledger.read_card(name))]


def has_own_cards() -> bool:
	"""Whether the account shows its page of cards where the shop sells none any more."""
	return any(ledger.read_card(name) for name in get_my_card_names())


def get_my_card_names() -> list[str]:
	"""The cards of the signed-in shopper's customer, the latest first."""
	if frappe.session.user == "Guest" or not ledger.has_cards():
		return []
	customer = get_cached_portal_customer(frappe.session.user)
	if not customer:
		return []
	return frappe.get_all(
		"Coupon Code", filters={"customer": customer}, pluck="name", order_by="creation desc, name"
	)


def get_worth(card: frappe._dict) -> float:
	"""What the card was sold for. One brought over from another shop may not say it: it is worth what is left."""
	meta = frappe.get_meta("Coupon Code")
	fields = [field for field in (VALUE, TILL_VALUE) if meta.has_field(field)]
	sold_for = (fields and frappe.db.get_value("Coupon Code", card.name, fields, as_dict=True)) or {}
	return max(flt(card.get(ledger.BALANCE), 2), *(flt(value, 2) for value in sold_for.values()), 0)


def is_taken_back(name: str) -> bool:
	return frappe.get_meta("Coupon Code").has_field(VOIDED_BY) and bool(
		frappe.db.get_value("Coupon Code", name, VOIDED_BY)
	)


def describe_card(card: frappe._dict, *, stamp: str | None = None, **drawn) -> dict:
	"""One card for a page. Holds the whole code: only for who may read it."""
	balance, worth = flt(card.get(ledger.BALANCE), 2), get_worth(card)
	refusal = ledger.refusal(card)
	return {
		"code": card.coupon_code,
		"balance": balance,
		"left": say_money(balance),
		"worth": say_money(worth) if worth else None,
		"share": min(100, round(100 * balance / worth, 1)) if worth else 0,
		"usable": not refusal,
		"valid_upto": date(card.valid_upto) if card.valid_upto else None,
		"note": say_state(card, balance, refusal),
		"drawing": draw_gift_card(worth, stamp=stamp, **drawn),
	}


def say_state(card, balance: float, refusal: str | None) -> str | None:
	if is_taken_back(card.name):
		return _("Taken back with its order")
	if balance <= 0:
		return _("Fully used")
	if refusal:
		if card.valid_from and getdate(card.valid_from) > getdate(today()):
			return _("Valid from {0}").format(date(card.valid_from))
		return _("Expired on {0}", context="Gift card").format(date(card.valid_upto))
	return _("Valid until {0}").format(date(card.valid_upto)) if card.valid_upto else None


# The cards an order bought


def get_order_cards(order: str) -> list[dict]:
	"""The cards bought with an order, once it is paid. The caller checks who reads: each one says its code."""
	names = get_sold_cards(order)
	if not names:
		return []
	from commera.commera_loyalty.emails import get_recipient

	sale = read_order(order)
	recipient = get_recipient(sale.contact_email, sale.customer)
	cards = []
	for name in names:
		card = ledger.read_card(name)
		if not card or is_taken_back(name):
			continue
		shown = describe_card(card, stamp=sale.get(shop.STAMP_FIELD), light=len(names) > FEW)
		about = [f"{shown['note']}." if shown["note"] else None]
		about.append(_("The code was also sent to {0}.").format(recipient) if recipient else None)
		cards.append(
			{
				**shown,
				"about": " ".join(filter(None, about)),
				"print_url": get_print_link(name),
				"forward": get_message(shown, sale.get(shop.STAMP_FIELD)),
			}
		)
	return cards


def read_order(order: str) -> frappe._dict:
	fields = ["customer", "contact_email", "company"]
	if frappe.get_meta("Sales Order").has_field(shop.STAMP_FIELD):
		fields.append(shop.STAMP_FIELD)
	return frappe.db.get_value("Sales Order", order, fields, as_dict=True)


def get_sold_cards(order: str) -> list[str]:
	"""Every card this order bought, the ones taken back too. One invoice can bill several orders."""
	if not frappe.get_meta("Coupon Code").has_field(SOLD_ROW):
		return []
	rows = frappe.get_all("Sales Invoice Item", {"sales_order": order, "docstatus": 1}, pluck="name")
	if not rows:
		return []
	return frappe.get_all("Coupon Code", {SOLD_ROW: ["in", rows]}, pluck="name", order_by="creation, name")


def is_waiting_for_cards(order: dict) -> bool:
	"""A card was ordered and its code comes with the payment, by transfer for instance."""
	ordered = any(line.get("gift_card") for line in order["items"])
	return (
		ordered
		and not order["is_cancelled"]
		and bool(get_minted_item())
		and not get_sold_cards(order["name"])
	)


def get_print_link(card_name: str, origin: str | None = None) -> str:
	"""The sheet to print. Its address opens this card and nothing of its order: a buyer sends his e-mail on to the one
	he gives the card to."""
	ref = ledger.get_ref(card_name)
	query = urlencode({"card": ref, "signature": sign_ref(ref)})
	if not origin:
		return f"{url(PRINT_PAGE)}?{query}"
	languages = StorefrontLanguages.load()
	language = languages.find(frappe.local.lang) or languages.default
	return urljoin(origin, f"/{language.code.lower()}{PRINT_PAGE}?{query}")


def sign_ref(ref: str) -> str:
	return hmac.new(get_encryption_key().encode(), f"gift-card:{ref}".encode(), hashlib.sha256).hexdigest()


def get_message(card: dict, stamp: str | None) -> dict:
	"""What the buyer writes to the one he gives the card to, for his own mail or his phone to send."""
	origin = get_order_email_origin(stamp)
	lines = [
		_("Here is a gift card worth {0} at {1}.").format(card["worth"], get_look(stamp)["name"]),
		_("Its code: {0}").format(card["code"]),
		_("Valid until {0}.").format(card["valid_upto"]) if card["valid_upto"] else None,
		_("Enter the code at checkout on {0}.").format(origin),
	]
	return {"subject": _("A gift card for you"), "text": "\n".join(filter(None, lines))}


def get_card_to_print(ref: str, signature: str) -> dict | None:
	if not hmac.compare_digest(cstr(signature).encode(), sign_ref(cstr(ref)).encode()):
		return None
	card = ledger.find_card(ref)
	if not card or is_taken_back(card.name):
		return None
	stamp = get_card_stamp(card.name)
	return {**describe_card(card, stamp=stamp), "site": urlsplit(get_order_email_origin(stamp)).netloc}


def get_card_stamp(card_name: str) -> str | None:
	"""The shop that sold the card, None for the main one."""
	if not all(
		frappe.get_meta(doctype).has_field(field)
		for doctype, field in (("Coupon Code", SOLD_INVOICE), ("Sales Invoice", shop.STAMP_FIELD))
	):
		return None
	invoice = frappe.db.get_value("Coupon Code", card_name, SOLD_INVOICE)
	return frappe.db.get_value("Sales Invoice", invoice, shop.STAMP_FIELD) if invoice else None


# The card that paid


def get_left_on_card(order: str) -> dict | None:
	"""After an order a card paid: `left` on it and `until` when, both None once it is used up. `paid` is there for a
	card sold without VAT: it pays as money, so the total of the order stays whole above it."""
	from commera.commera_loyalty.cart import ADDED, CARD, TAKEN, get_label
	from commera.commera_loyalty.orders import get_amount_paid_by_card, get_total

	fields = [CARD, TAKEN, ADDED, "rounded_total", "grand_total"]
	paid = frappe.db.get_value("Sales Order", order, fields, as_dict=True)
	if not paid or flt(paid.get(TAKEN)) <= 0:
		return None
	card = ledger.read_card(paid.get(CARD))
	if not card:
		return None
	left, amount = flt(card.get(ledger.BALANCE), 2), get_amount_paid_by_card(paid)
	rest = max(flt(get_total(paid) - amount, 2), 0)
	return {
		"left": say_money(left) if left > 0 else None,
		"until": date(card.valid_upto) if left > 0 and card.valid_upto else None,
		"paid": {"label": get_label(card.coupon_code), "amount": amount, "rest": rest} if amount else None,
	}
