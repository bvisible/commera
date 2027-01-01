# //// Neoffice — added file (no upstream equivalent)
"""Who a delivery is for, and who comes for an order collected in store. Upstream reads the name typed at checkout for a new customer alone: an account that sent a gift
lost it, and the parcel left in the buyer's name. The name stays on the address, as its title, where the account already
puts one its holder chose. Neither the account nor the customer changes: not the name, not the phone."""

import frappe
from frappe import _
from frappe.utils.data import cstr

from commera.checkout.guest import is_guest
from commera.customers.addresses import get_checkout_address_title, get_recipient_name
from commera.localization import street

KINDS = {"billing_address": "Billing", "shipping_address": "Shipping"}
COLLECTOR_FIELDS = ("commera_pickup_person", "commera_pickup_phone")
MAX_PHONE_LENGTH = 40
COMPANIES = ("Company", "Partnership")


def read_name(address_title: str | None, *customers: str) -> str:
	"""The name an address was given: none when the checkout titled it after its customer (« Shop Shipping Address - … »), nor
	when the ERP did, with the customer's id."""
	title = cstr(address_title).strip()
	return title if get_recipient_name({"address_title": title}) == title and title not in customers else ""


def describe_recipient(order) -> dict:
	"""For the merchant and the label of the parcel: the name on the order's delivery address when it is not the customer's,
	and the phone typed with it."""
	address = order.shipping_address_name or order.customer_address
	typed = address and frappe.db.get_value("Address", address, ["address_title", "phone"], as_dict=True)
	name = read_name(typed.address_title, order.customer) if typed else ""
	if not name or is_same(name, order.customer_name):
		return {"recipient": None, "recipient_phone": None}
	return {"recipient": name, "recipient_phone": typed.phone}


def name_contact(address, customer_name: str | None) -> dict:
	"""Who a carrier delivers to, `address` being the document: the name typed for it, after the company the postman looks for.
	Without a customer the address is the shop's own."""
	title = address.address_title
	if not customer_name:
		return {"contact_name": title, "company_name": title}
	customer = find_customer(address, customer_name)
	name = read_name(title, customer.name if customer else "")
	if not name or is_same(name, customer_name):
		return {"contact_name": customer_name, "company_name": None}
	if not customer or customer.customer_type not in COMPANIES:
		return {"contact_name": name, "company_name": None}
	both = name if customer_name.casefold() in name.casefold() else f"{customer_name}, {name}"
	return {"contact_name": both, "company_name": customer_name}


def greet(order) -> str:
	"""« Hello Mrs Example, », by the title and the name of the order's contact. The customer's name is of no help: many shops write
	the family name first, so its first word greets nobody."""
	who = read_person(order)
	if not who:
		return _("Hello,")
	title = _(who.salutation) if who.salutation else who.first_name
	return _("Hello {0},").format(" ".join(filter(None, (title, who.last_name))))


def read_person(order):
	"""Who ordered, when written as a person is, a first name and a family name: the contact, else the account of the e-mail."""
	names = ["first_name", "last_name"]
	for doctype, name, fields in (
		("Contact", order.get("contact_person"), ["salutation", *names]),
		("User", order.get("contact_email"), names),
	):
		who = name and frappe.db.get_value(doctype, name, fields, as_dict=True)
		if who and who.first_name and who.last_name:
			return who


def read_first_name(order) -> str:
	who = read_person(order)
	return who.first_name if who else cstr(order.customer_name).split(" ")[0]


def find_customer(address, customer_name: str):
	"""Of those linked to the address, the one the order names; it may have been renamed since, and be the only one."""
	ids = [link.link_name for link in address.links if link.link_doctype == "Customer"]
	fields = ["name", "customer_name", "customer_type"]
	linked = frappe.get_all("Customer", {"name": ["in", ids]}, fields) if ids else []
	alone = linked[0] if len(linked) == 1 else None
	return next((customer for customer in linked if customer.customer_name == customer_name), alone)


def named(party_name: str, address: dict, address_type: str) -> dict:
	"""One address of the checkout, titled with the name typed. Unnamed, it is the customer's own: the browser chooses no title."""
	kind = next(kind for kind, its_type in KINDS.items() if its_type == address_type)
	person = {**(address.get(kind) or {}), "address_title": None}
	if not party_name:
		return person
	typed = get_typed_name(person)
	customer = frappe.db.get_value("Customer", party_name, ["customer_name", "customer_type"], as_dict=True)
	# The customer's name alone: a user renamed since types the new one, and nobody else would read it.
	if not typed or is_same(typed, get_own_names([customer.customer_name], address)[0]):
		return {**person, "address_title": get_checkout_address_title(address_type, party_name)}
	if customer.customer_type in COMPANIES:  # the postman looks for the company
		typed = f"{customer.customer_name}, {typed}"
	return {**person, "address_title": typed[: frappe.db.VARCHAR_LEN]}


def find_address(filters: list, party_name: str) -> list[str]:
	"""The same address typed again is not filed twice, and never handed over from another person's. One its holder titled
	with the customer's name in the account is theirs too."""
	own = [get_checkout_address_title(address_type, party_name) for address_type in KINDS.values()]
	customer_name = frappe.db.get_value("Customer", party_name, "customer_name")
	filters = [
		["Address", "address_title", "in", [*own, customer_name]]
		if row[1] == "address_title" and row[3] in own
		else row
		for row in filters
	]
	typed = {field: value for _doctype, field, how, value in filters if how == "="}
	line, apart = typed.get("address_line1"), street.house_number_fields()
	compared = (
		("address_line1", *apart) if line and apart else ()
	)  # each « Continue » filed « Rue du Midi 10 » again
	# The filters join Dynamic Link: Frappe 16 qualifies a bare order_by column, Frappe 15 leaves it ambiguous (MySQL 1052).
	found = frappe.get_all(
		"Address",
		filters=[row for row in filters if row[1] not in compared],
		fields=["name", *compared],
		order_by="`tabAddress`.creation desc",
	)
	number = typed.get(street.HOUSE_NUMBER_FIELD)
	return [row.name for row in found if not compared or street.is_same_line(row, line, number)]


def set_collector(quotation, address: dict, save_contact_details) -> None:
	"""Who comes for an order collected in store, in `billing_address`: upstream asks for no name, and a guest was a customer
	named after his e-mail. Said by nobody, what the cart already knows stays."""
	person = address.get("billing_address") or {}
	first_name, last_name, phone = (
		cstr(person.get(key)).strip() for key in ("first_name", "last_name", "phone_number")
	)
	if not first_name:
		return
	from commera.customers.sign_in import validate_user_names  # it writes e-mails, which read a name here

	validate_user_names(first_name, last_name)
	names = " ".join(name for name in (first_name, last_name) if name)
	quotation.update(dict(zip(COLLECTOR_FIELDS, (names, phone[:MAX_PHONE_LENGTH]), strict=True)))
	# The holder of an account may send somebody else: neither that person's name nor phone is the account's.
	save_contact_details(quotation, address if quotation.custom_guest_cart_key else {})


def leave_out_their_phones(party_name: str, address: dict) -> dict:
	"""What the contact of the account learns from the checkout: not the phone of the person it sends to. « Marie Rochat »
	on the account of Marie Claire Rochat is herself, and her phone is kept."""
	own = [set(name.casefold().split()) for name in get_own_names(get_known_names(party_name), address)]
	kept = dict(address)
	for kind in KINDS:
		typed = set(get_typed_name(address.get(kind) or {}).casefold().split())
		if typed and not any(typed <= name or name <= typed for name in own if name):
			kept[kind] = {**address[kind], "phone_number": None}
	return kept


def get_own_names(names: list[str], address: dict) -> list[str]:
	"""An account still named after its e-mail takes the first billing name typed (replace_placeholder_names)."""
	from commera.customers.sign_in import get_placeholder_first_name

	billing = address.get("billing_address") or {}
	email = billing.get("email") if is_guest() else frappe.session.user
	unnamed = get_placeholder_first_name(cstr(email))
	return [name for name in names if name != unnamed] or [get_typed_name(billing)]


def get_known_names(party_name: str) -> list[str]:
	names = [frappe.db.get_value("Customer", party_name, "customer_name")]
	if not is_guest():
		names.append(frappe.db.get_value("User", frappe.session.user, "full_name"))
	return [name for name in names if name]


def get_typed_name(person: dict) -> str:
	return " ".join(part for key in ("first_name", "last_name") for part in cstr(person.get(key)).split())


def is_same(one: str | None, other: str | None) -> bool:
	return " ".join(cstr(one).split()).casefold() == " ".join(cstr(other).split()).casefold()
