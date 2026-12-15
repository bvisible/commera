# //// Neoffice — added file (no upstream equivalent)
"""A Swiss street address behind `commera_swiss_address`: where erpnextswiss keeps the house number apart
(`custom_house_number`), this joins street and number again for every reader, and says whether a form asks for it."""

import re

import frappe
from frappe import _
from frappe.utils import cstr

from commera.webshop_catalog.keys import is_on

HOUSE_NUMBER_FIELD = "custom_house_number"
SWITZERLAND = "Switzerland"
SWISS_POSTCODE = re.compile(r"\d{4}")


def is_active() -> bool:
	return is_on("swiss_address")


def has_house_number_field() -> bool:
	return bool(frappe.get_meta("Address").has_field(HOUSE_NUMBER_FIELD))


def keeps_house_number() -> bool:
	"""The key is on and the site stores the number apart from the street."""
	return is_active() and has_house_number_field()


def house_number_fields() -> tuple[str, ...]:
	"""The Address fieldnames a reader adds to its query to know the number."""
	return (HOUSE_NUMBER_FIELD,) if keeps_house_number() else ()


def compose_street_line(street: str | None, number: str | None) -> str:
	street, number = cstr(street).strip(), cstr(number).strip()
	if not number or street.endswith(f" {number}") or street == number:
		return street
	return f"{street} {number}".strip()


def get_street_line(address) -> str:
	"""The street with its house number, from an Address row. The raw `address_line1` where the key is off."""
	line = cstr(address.get("address_line1"))
	if not keeps_house_number():
		return line
	return compose_street_line(line, address.get(HOUSE_NUMBER_FIELD))


def add_street_keys(result: dict, address=None) -> dict:
	"""`result` with the `street_line` and `house_number` of `address` (itself by default); as it is with the key off."""
	address = result if address is None else address
	if is_active():
		result["street_line"] = get_street_line(address)
		if has_house_number_field():
			result["house_number"] = cstr(address.get(HOUSE_NUMBER_FIELD))
	return result


def get_house_number_values(address: dict, current_line: str | None = None) -> dict:
	"""The Address fieldnames to write for a `house_number` sent: its own field, else joined to the street line.

	`current_line` is the line of the address being edited, for a request that sends the number alone."""
	if not is_active() or "house_number" not in address:
		return {}
	number = cstr(address["house_number"]).strip()
	if has_house_number_field():
		return {HOUSE_NUMBER_FIELD: number}
	line = address["address_line1"] if "address_line1" in address else current_line
	return {"address_line1": compose_street_line(line, number)}


def validate_postcode(values: dict, current=None) -> dict:
	"""Refuse a Swiss NPA that is not four digits (key on) and trim it, in the `values` about to be written.

	`current` is the Address being edited; a legacy value stays unless the request sends the country or the NPA."""
	if not is_active() or not ({"pincode", "country"} & set(values)):
		return values
	country = values["country"] if "country" in values else getattr(current, "country", None)
	if country != SWITZERLAND:
		return values
	pincode = cstr(values["pincode"] if "pincode" in values else getattr(current, "pincode", None)).strip()
	if pincode and not SWISS_POSTCODE.fullmatch(pincode):
		frappe.throw(_("A Swiss postal code (NPA) has four digits."))
	if "pincode" in values:
		values["pincode"] = pincode
	return values


def get_form_config() -> dict | None:
	"""What a storefront address form needs to ask for a Swiss address; None with the key off."""
	if not is_active():
		return None
	from commera.localization.address_states import get_state_codes

	return {"house_number": has_house_number_field(), "cantons": get_state_codes(SWITZERLAND)}
