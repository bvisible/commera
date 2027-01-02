# //// Neoffice — added file (no upstream equivalent)
"""A postal address as its country writes it, for every screen: street and house number joined (erpnextswiss keeps
the number in `custom_house_number`), postal code before or after the town. And what a Swiss form asks for."""

import re

import frappe
import pycountry
from frappe import _
from frappe.utils import cstr

HOUSE_NUMBER_FIELD = "custom_house_number"
SWITZERLAND = "Switzerland"
SWISS_POSTCODE = re.compile(r"\d{4}")
ITALY = "Italy"
# Where the postal code is written before the town. Every other country keeps upstream's "City, State PIN".
POSTCODE_FIRST = (SWITZERLAND, "Liechtenstein", "France", "Germany", "Austria", ITALY)
# Where the house number is written before the street, "12 rue des Granges". It ends the line everywhere else.
NUMBER_FIRST = (
	"France",
	"Monaco",
	"Luxembourg",
	"United Kingdom",
	"Ireland",
	"United States",
	"Canada",
	"Australia",
	"New Zealand",
	"India",
)


def has_house_number_field() -> bool:
	return bool(frappe.get_meta("Address").has_field(HOUSE_NUMBER_FIELD))


def keeps_house_number() -> bool:
	"""The site stores the number apart from the street."""
	return has_house_number_field()


def house_number_fields() -> tuple[str, ...]:
	"""The Address fieldnames a reader adds to its query to know the number."""
	return (HOUSE_NUMBER_FIELD,) if keeps_house_number() else ()


def compose_street_line(street: str | None, number: str | None, country: str | None = None) -> str:
	"""The street and its number on one line, in the order of `country`; a number already there is not repeated."""
	street, number = cstr(street).strip(), cstr(number).strip()
	if not number or street.endswith(f" {number}") or street == number:
		return street
	if country in NUMBER_FIRST:
		return street if street.startswith(f"{number} ") else f"{number} {street}".strip()
	return f"{street} {number}".strip()


def is_same_line(address, line: str | None, number: str | None = None) -> bool:
	"""Whether `line`, as somebody typed it, is the street of an Address row: erpnextswiss takes the number out on save."""
	parts = (f"{cstr(line)}{cstr(number)}", address.address_line1, address.get(HOUSE_NUMBER_FIELD))
	typed, its_street, its_number = (re.sub(r"\W", "", cstr(part)).casefold() for part in parts)
	return typed in (its_street + its_number, its_number + its_street)


def get_street_line(address) -> str:
	"""The street with its house number, from an Address row. The raw `address_line1` where the site keeps no
	number apart."""
	line = cstr(address.get("address_line1"))
	if not keeps_house_number():
		return line
	return compose_street_line(line, address.get(HOUSE_NUMBER_FIELD), address.get("country"))


def get_address_lines(address, keep_country: bool = False) -> list[str]:
	"""An Address row, one part per line: "Rue du Midi 10", "1003 Lausanne". Where the postal code comes first, the
	country is left out when it is the shop's own; `keep_country` writes it all the same."""
	# Not Frappe's Address Template: each site edits its own, ours put the postal code first for India too, and all
	# of them end with the country, the phone and the e-mail.
	part = {
		fieldname: cstr(address.get(fieldname)).strip()
		for fieldname in ("address_line2", "city", "state", "pincode", "country")
	}
	country = part["country"]
	if country in POSTCODE_FIRST:
		# The post of these countries does without the state or the canton, but for Italy: "20121 Milano (MI)".
		town = part["city"] or part["state"]
		if country == ITALY and part["city"] and part["state"]:
			town = f"{town} ({part['state']})"
		locality = f"{part['pincode']} {town}".strip()
		if not keep_country and country == get_shop_country():
			country = ""
	else:
		place = ", ".join(value for value in (part["city"], part["state"]) if value)
		locality = f"{place} {part['pincode']}".strip()
	lines = (get_street_line(address).strip(), part["address_line2"], locality, _(country) if country else "")
	return [line for line in lines if line]


def format_address(address, keep_country: bool = False) -> str | None:
	"""The lines of an Address row as one text, None when it has none."""
	return "\n".join(get_address_lines(address, keep_country)) or None


def can_read_address(name: str) -> bool:
	"""Whether this person may read the Address an order names. One deleted since is judged by the same rights on its name
	alone: Frappe answers that it does not exist, and the whole order would be said missing."""
	doc = name if frappe.db.exists("Address", name) else frappe.get_doc({"doctype": "Address", "name": name})
	return frappe.permissions.has_permission("Address", doc=doc, ptype="read", print_logs=False)


def get_shop_country() -> str | None:
	# Imported here: country_switcher reads the markets, which read modules that import this one.
	from commera.localization.country_switcher import get_store_country

	return get_store_country()


def add_street_keys(result: dict, address=None) -> dict:
	"""`result` with the `street_line` of `address` (itself by default), its `lines` ready to show, and its
	`house_number` where the site keeps the number apart."""
	address = result if address is None else address
	result["street_line"] = get_street_line(address)
	result["lines"] = get_address_lines(address)
	if has_house_number_field():
		result["house_number"] = cstr(address.get(HOUSE_NUMBER_FIELD))
	return result


def get_delivery(quotation, addresses: dict) -> dict | None:
	"""The delivery address of a checkout, its first line the name it is sent to: a buyer sends a gift to somebody else."""
	from commera.customers.addresses import get_recipient_name  # core imports this module

	address = addresses.get(quotation.shipping_address_name)
	if not address:
		return None
	buyer = frappe._dict(name=quotation.party_name, customer_name=quotation.customer_name)
	name = get_recipient_name(address, buyer)
	return {**address, "lines": [name, *address["lines"]] if name else address["lines"]}


def get_house_number_values(address: dict, current_line: str | None = None) -> dict:
	"""The Address fieldnames to write for a `house_number` sent: its own field, else joined to the street line.

	`current_line` is the line of the address being edited, for a request that sends the number alone."""
	if "house_number" not in address:
		return {}
	number = cstr(address["house_number"]).strip()
	if has_house_number_field():
		return {HOUSE_NUMBER_FIELD: number}
	line = address["address_line1"] if "address_line1" in address else current_line
	return {"address_line1": compose_street_line(line, number, address.get("country"))}


def validate_postcode(values: dict, current=None) -> dict:
	"""Refuse a Swiss NPA that is not four digits and trim it, in the `values` about to be written.

	`current` is the Address being edited; a legacy value stays unless the request sends the country or the NPA."""
	if not ({"pincode", "country"} & set(values)):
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


def add_form_values(values: dict, address: dict, current=None) -> None:
	"""What a Swiss form sends, in the `values` about to be written: the number apart, a postal code of four digits."""
	values |= get_house_number_values(address, current and current.address_line1)
	validate_postcode(values, current)


def get_cantons() -> dict[str, str]:
	"""{two letters: canton}, accents kept: « Genève » is what an address of the ERP says, and a list of « Geneve » left the
	canton of its customer empty. The two letters are what GeoAdmin answers."""
	return {
		canton.code.split("-", 1)[1]: canton.name for canton in pycountry.subdivisions.get(country_code="CH")
	}


def get_form_config() -> dict:
	"""What a storefront address form needs to ask for a Swiss address."""
	return {"house_number": has_house_number_field(), "cantons": get_cantons()}
