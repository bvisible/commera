# //// Neoffice — added file (no upstream equivalent): upstream opens a quote to an approved wholesale account alone.
"""Who a quote opens to: its customer signed in, the person it was sent to, or whoever holds the link of its e-mail, a
key kept on the quote as an order's is (order_access.py). A wholesale quote opens to its account only."""

import hmac
from urllib.parse import quote as quoted

import frappe
from frappe.utils import add_days, cint, cstr, getdate, nowdate

from commera import shop
from commera.b2b.neo_settings import get_buyer_customer, is_reseller
from commera.b2b.settings import is_b2b_enabled
from commera.core import get_user_email
from commera.guest import is_guest, is_guest_cart, set_guest_cart_cookie
from commera.neo_core import is_guest_record

KEY_FIELD = "custom_quote_access_key"
# A draft discarded at the desk (keep_untold).
NEVER_SENT_FIELD = "custom_quote_never_sent"
BROWSER_FIELD = "custom_guest_cart_key"

# How this request opened the quote, kept on `quotation.flags.quote_access`.
OWNER, CONTACT, LINK = "owner", "contact", "link"


def get_access(quotation, customer=None, key: str | None = None) -> str | None:
	"""OWNER: their customer's quote. CONTACT: signed in with the address it was sent to, and it goes to their customer.
	LINK: holds its key, or is the browser that began to pay with it (the page a payment comes back to carries no key)."""
	if not cint(quotation.get("commera_is_b2b_quote")):
		return None
	wholesale = cint(quotation.get("commera_is_wholesale"))
	if wholesale and not is_b2b_enabled():
		return None
	customer = customer or get_buyer_customer()
	if customer and quotation.quotation_to == "Customer" and quotation.party_name == customer.name:
		return OWNER
	if wholesale:
		return None
	if is_contact(quotation):
		return CONTACT if changes_hands(quotation) else LINK
	if opens_with(quotation, key) or is_guest_cart(quotation.name):
		return LINK
	return None


def may_act(quotation, customer=None) -> bool:
	"""Reading a quote is not acting on it: a wholesale one is accepted, paid or refused by an approved account."""
	customer = customer or get_buyer_customer()
	access = quotation.flags.quote_access or get_access(quotation, customer)
	if not access:
		return False
	return is_reseller(customer) if cint(quotation.get("commera_is_wholesale")) else True


def is_contact(quotation) -> bool:
	"""Signing in proved the address is theirs, as for the orders placed without an account (order_access.py)."""
	if is_guest():
		return False
	email = cstr(get_user_email(frappe.session.user)).strip().lower()
	return bool(email) and cstr(quotation.contact_email).strip().lower() == email


def changes_hands(quotation) -> bool:
	"""A quote to a lead, or on the record of an order without an account, goes to whoever signs in with its address. That
	of an established customer stays theirs, whoever the merchant writes to: they pay it as the holder of a link does."""
	return quotation.quotation_to != "Customer" or is_guest_record(quotation.party_name)


def is_open_on_the_portal(doc, ptype="read", user=None, verbose=False) -> bool:
	"""ERPNext's own pages (/quotations/<name>, /printview) open a customer's draft, prices included: one asked in the shop
	is closed there until it is sent. A hook of hooks.py, which only refuses: ERPNext's own check is asked too."""
	was_sent = cint(doc.docstatus) and not cint(doc.get(NEVER_SENT_FIELD))
	return bool(was_sent) or not cint(doc.get("commera_is_b2b_quote"))


def keep_untold(quotation, method=None) -> None:
	"""Frappe 16 closes a draft by « Discard »: cancelled, as a quote that was sent, and never read by its buyer."""
	quotation.db_set(NEVER_SENT_FIELD, 1, update_modified=False)


def set_access_key(quotation) -> str | None:
	"""The key of a quote about to be sent. None for a wholesale quote: its buyer signs in."""
	if cint(quotation.get("commera_is_wholesale")) or not quotation.contact_email:
		return None
	if not quotation.get(KEY_FIELD):
		quotation.db_set(KEY_FIELD, frappe.generate_hash(length=32), update_modified=False)
	return quotation.get(KEY_FIELD)


def opens_with(quotation, key: str | None) -> bool:
	stored = cstr(quotation.get(KEY_FIELD))
	if not key or not stored or not hmac.compare_digest(cstr(key).encode(), stored.encode()):
		return False
	return is_within_link_window(quotation)


def is_within_link_window(quotation) -> bool:
	"""The link lives as long as the quote, then as many days as an order's link does (0: for ever)."""
	link_days = cint(frappe.get_cached_value("Commera Settings", "Commera Settings", "guest_order_link_days"))
	if not link_days or not quotation.valid_till:
		return True
	return getdate(nowdate()) <= getdate(add_days(quotation.valid_till, link_days))


def get_quote_link(quotation, *, with_key: bool = True) -> str:
	"""The buyer's page for the quote, in the shop it was asked in and, for its contact, with its key."""
	from commera.notifications import get_quote_path

	path = get_quote_path(quotation)
	if with_key and (key := quotation.get(KEY_FIELD)):
		path = f"{path}&key={quoted(key)}"
	return shop.get_url(path, quotation.get(shop.STAMP_FIELD))


def stamp_paying_browser(quotation) -> None:
	"""Whoever pays by the link pays as a guest: the confirmation page answers this browser alone, and a method kept for
	the customer's group, or a payment on invoice, is not offered on an e-mail. A signed-in payer takes the mark off."""
	key = set_guest_cart_cookie() if quotation.flags.quote_access == LINK else None
	if key != (quotation.get(BROWSER_FIELD) or None):
		quotation.db_set(BROWSER_FIELD, key, update_modified=False)


def read_as_guest(quotation) -> None:
	"""In memory only: what the link's holder is offered before the payment starts, see stamp_paying_browser."""
	if quotation.flags.quote_access == LINK and not quotation.get(BROWSER_FIELD):
		quotation.set(BROWSER_FIELD, LINK)
