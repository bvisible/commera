# //// Neoffice — added file (no upstream equivalent): upstream's buyer accepts and pays in one go, from their account.
"""« Accept and pay », step by step: the quote goes to its customer, then the address, then the payment (quotes.py)."""

import frappe
from frappe import _
from frappe.utils import cstr, get_datetime

from commera.b2b import quote_access, quote_destination, quote_party
from commera.b2b.quotes import (
	QuoteTermsError,
	get_quoted_country,
	has_address_fields,
	has_quoted_address_changed,
	is_address_from_link,
	price_destination,
	validate_quote_destination,
	validate_quote_payable,
)
from commera.checkout.addresses import add_customer_address
from commera.checkout_state import validate_cart_is_not_in_checkout
from commera.core import system_user_session
from commera.localization import street
from commera.localization.address_states import normalize_phone, normalize_state

ADDRESS_FIELDS = ("address_line1", "address_line2", "city", "state", "pincode", "country", "phone")
QUOTED = ("customer_address", "address_display", "shipping_address_name", "shipping_address")


def accept(quotation, customer=None) -> None:
	"""Accepting comes before paying: a lead becomes the customer who is billed. Safe to repeat."""
	validate_quote_payable(quotation, customer)
	quote_party.settle_customer(quotation)


def set_address(quotation, customer, delivery: dict, billing: dict | None = None) -> None:
	"""The address typed on the quote's page: it becomes the customer's, and the quote's when what the merchant quoted
	holds there."""
	accept(quotation, customer)
	validate_cart_is_not_in_checkout(quotation.name)
	replaced = {quotation.customer_address, quotation.shipping_address_name} - {None, ""}
	if replaced and not is_address_from_link(quotation):
		frappe.throw(_("This quote was made for its address. Ask the store for a revised quote."))
	quoted = {}
	if replaced:
		if has_quoted_address_changed(quotation):
			frappe.throw(_("This address has changed. Ask the store for a revised quote."))
		# Read before it goes: a quote made without VAT for abroad does not follow its buyer home.
		quoted["quoted_charges"] = price_destination(quotation, {})
		quoted["quoted_country"] = get_quoted_country(quotation)
		earlier = {field: quotation.get(field) for field in QUOTED}
		quotation.db_set(dict.fromkeys(QUOTED), update_modified=False)
	shipping = add_address(quotation, delivery, "Shipping")
	invoicing = add_address(quotation, billing, "Billing") if billing else shipping
	was_asked = set(quote_destination.get_asked(quotation).values())
	if not move_to(quotation, invoicing, shipping, **quoted) and replaced:
		quotation.db_set(earlier, update_modified=False)
	in_use = {quotation.customer_address, quotation.shipping_address_name}
	in_use |= set(quote_destination.get_asked(quotation).values())
	for name in (replaced | was_asked) - in_use:
		forget_typed_address(quotation, name)


def set_saved_address(quotation, customer, name: str) -> None:
	"""One of the addresses of their account, picked on the quote's page: for what the quote has none of yet."""
	accept(quotation, customer)
	if quotation.flags.quote_access == quote_access.LINK:
		raise frappe.PermissionError
	validate_cart_is_not_in_checkout(quotation.name)
	move_to(
		quotation,
		None if quotation.customer_address else name,
		None if quotation.shipping_address_name else name,
	)


def move_to(quotation, invoicing: str | None, shipping: str | None, **quoted) -> bool:
	"""False: the quote was not made for that address. It keeps its own, and the shop is asked for one that is."""
	try:
		validate_quote_destination(quotation, invoicing, shipping, **quoted)
	except QuoteTermsError:
		frappe.clear_last_message()
		quote_destination.ask_for(
			quotation,
			shipping or quotation.shipping_address_name or invoicing,
			invoicing or quotation.customer_address or shipping,
		)
		return False
	quote_destination.forget(quotation)
	return True


def add_address(quotation, address: dict, address_type: str) -> str:
	values = {key: cstr(address.get(key)).strip() for key in ADDRESS_FIELDS}
	values["phone"] = normalize_phone(values["phone"]) or ""
	values["state"] = normalize_state(values["country"], values["state"]) if values["state"] else ""
	values |= street.get_house_number_values({**address, **values})
	street.validate_postcode(values)
	if not has_address_fields(values):
		frappe.throw(_("Choose a complete address with a street, city and country."))
	name = " ".join(cstr(address.get(key)).strip() for key in ("first_name", "last_name")).strip()
	with system_user_session():
		doc = add_customer_address(
			quotation.party_name,
			{
				**{key: value for key, value in values.items() if value},
				"address_type": address_type,
				"address_title": cstr(address.get("company")).strip()
				or name
				or quotation.contact_display
				or quotation.customer_name,
			},
		)
	return doc.name


def forget_typed_address(quotation, name: str) -> None:
	"""An address typed for this quote, then corrected, does not stay in the customer's book. It was made here, by the
	ERP and after the quote: one its buyer saved in their account is theirs."""
	made_by, made_on = frappe.db.get_value("Address", name, ["owner", "creation"])
	if made_by != "Administrator" or get_datetime(made_on) <= get_datetime(quotation.creation):
		return
	if quote_destination.is_asked_elsewhere(quotation, name):
		return
	frappe.db.savepoint("typed_address")
	try:
		frappe.delete_doc("Address", name, ignore_permissions=True)
	except frappe.LinkExistsError:
		frappe.db.rollback(save_point="typed_address")
		frappe.clear_last_message()
