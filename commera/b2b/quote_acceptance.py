# //// Neoffice — added file (no upstream equivalent): upstream's buyer accepts and pays in one go, from their account.
"""« Accept and pay », step by step: the quote goes to its customer, then the address, then the payment (quotes.py)."""

import frappe
from frappe import _
from frappe.utils import cstr, get_datetime

from commera.b2b import quote_access, quote_destination, quote_party
from commera.b2b.neo_quotes import (
	QuoteTermsError,
	get_quoted_country,
	has_quoted_address_changed,
	is_address_from_link,
	price_destination,
	quote_ships_to,
)
from commera.b2b.quotes import (
	get_customer_addresses,
	get_quote_address_countries,
	has_address_fields,
	save_quote_fields,
	validate_quote_destination,
	validate_quote_payable,
)
from commera.checkout.addresses import add_customer_address
from commera.checkout.session import validate_cart_is_not_in_checkout
from commera.localization import street
from commera.localization.address_states import normalize_phone, normalize_state
from commera.neo_core import is_also_somebody_elses
from commera.platform.session import system_user_session
from commera.shipping.audience import are_delivered_alike

ADDRESS_FIELDS = ("address_line1", "address_line2", "city", "state", "pincode", "country", "phone")
DELIVERED = ("shipping_address_name", "shipping_address")
QUOTED = ("customer_address", "address_display", *DELIVERED)


def accept(quotation, customer=None) -> None:
	"""Accepting comes before paying: a lead becomes the customer who is billed. Safe to repeat."""
	validate_quote_payable(quotation, customer)
	quote_party.settle_customer(quotation)


def set_address(quotation, customer, delivery: dict, billing: dict | None = None) -> None:
	"""The address typed on the quote's page: it becomes the customer's, and the quote's when what the merchant quoted
	holds there."""
	accept(quotation, customer)
	if quotation.custom_is_store_pickup:
		return
	validate_cart_is_not_in_checkout(quotation.name)
	replaced = {quotation.customer_address, quotation.shipping_address_name} - {None, ""}
	if replaced and not is_address_from_link(quotation):
		frappe.throw(_("This quote was made for its address. Ask the store for a revised quote."))
	quoted = {}
	if replaced:
		earlier, quoted = take_off(quotation, QUOTED)
	shipping = add_address(quotation, delivery, "Shipping")
	invoicing = add_address(quotation, billing, "Billing") if billing else shipping
	was_asked = set(quote_destination.get_asked(quotation).values())
	if is_beyond_the_border(quotation, shipping):
		check_deliverable(quotation, shipping)
		quote_destination.ask_for(quotation, shipping, invoicing)
		moved = False
	else:
		moved = move_to(quotation, invoicing, shipping, **quoted)
	if not moved and replaced:
		quotation.db_set(earlier, update_modified=False)
	in_use = {quotation.customer_address, quotation.shipping_address_name}
	in_use |= set(quote_destination.get_asked(quotation).values())
	for name in (replaced | was_asked) - in_use:
		forget_typed_address(quotation, name)


def set_saved_address(quotation, customer, name: str) -> None:
	"""One of the addresses of their account, picked on the quote's page: for what the quote has none of yet, else for its
	delivery. The invoice keeps its own, and the shop reads the change on the quote."""
	accept(quotation, customer)
	if quotation.flags.quote_access == quote_access.LINK:
		raise frappe.PermissionError
	if name not in {row.name for row in get_customer_addresses(quotation.party_name)}:
		raise frappe.PermissionError
	if quotation.custom_is_store_pickup:
		return
	validate_cart_is_not_in_checkout(quotation.name)
	if not quotation.shipping_address_name:
		if is_beyond_the_border(quotation, name):
			check_deliverable(quotation, name)
			quote_destination.ask_for(quotation, name, quotation.customer_address or name)
		else:
			move_to(quotation, None if quotation.customer_address else name, name)
		return
	if not quotation.customer_address:
		move_to(quotation, name, None)
		return
	is_its_own = name == quotation.shipping_address_name
	if not is_its_own:
		check_deliverable(quotation, name)
	if has_quoted_address_changed(quotation) or not (is_its_own or is_priced_alike(quotation, name)):
		quote_destination.ask_for(quotation, name, quotation.customer_address)
	elif is_its_own:
		quote_destination.forget(quotation)
	else:
		earlier, quoted = take_off(quotation, DELIVERED)
		if move_to(quotation, None, name, **quoted):
			lines = frappe.utils.escape_html(", ".join(quote_destination.get_lines(name)))
			quotation.add_comment("Info", _("The customer changed the delivery address: {0}").format(lines))
		else:
			quotation.db_set(earlier, update_modified=False)


def is_priced_alike(quotation, name: str) -> bool:
	"""The merchant priced an address they knew. Another one of the same country pays the same when the shop says itself
	that its delivery does. Where they priced none, `move_to` says what holds."""
	country = quotation.get(quote_destination.PRICED_FIELD)
	return not country or (
		not is_beyond_the_border(quotation, name) and are_delivered_alike(quotation, country, country)
	)


def is_beyond_the_border(quotation, name: str) -> bool:
	"""Of the country the quote was priced for: the VAT is another one, whatever the rules of the site make of it."""
	country = quotation.get(quote_destination.PRICED_FIELD)
	return bool(country) and frappe.db.get_value("Address", name, "country") != country


def check_deliverable(quotation, name: str) -> None:
	"""The shop is asked for what it can serve only."""
	address = frappe.get_doc("Address", name)
	if not has_address_fields(address):
		frappe.throw(_("Choose a complete address with a street, city and country."))
	countries = {row["name"] for row in get_quote_address_countries(quotation)}
	if address.country not in countries or not quote_ships_to(address.country):
		frappe.throw(_("We do not deliver to {0}. Please choose another address.").format(_(address.country)))


def take_off(quotation, fields: tuple[str, ...]) -> tuple[dict, dict]:
	"""The address goes. What it was, and what was quoted for it, are read before: a quote made without VAT for abroad does
	not follow its buyer home."""
	if has_quoted_address_changed(quotation):
		frappe.throw(_("This address has changed. Ask the store for a revised quote."))
	quoted = {
		"quoted_charges": price_destination(quotation, {}),
		"quoted_country": get_quoted_country(quotation),
	}
	earlier = {field: quotation.get(field) for field in fields}
	quotation.db_set(dict.fromkeys(fields), update_modified=False)
	return earlier, quoted


def move_to(quotation, invoicing: str | None, shipping: str | None, **quoted) -> bool:
	"""False: the quote was not made for that address. It keeps its own, and the shop is asked for one that is."""
	try:
		save_quote_fields(quotation, validate_quote_destination(quotation, invoicing, shipping, **quoted))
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
	if is_also_somebody_elses(name, quotation.quotation_to, quotation.party_name):
		return
	frappe.db.savepoint("typed_address")
	try:
		frappe.delete_doc("Address", name, ignore_permissions=True)
	except frappe.LinkExistsError:
		frappe.db.rollback(save_point="typed_address")
		frappe.clear_last_message()
