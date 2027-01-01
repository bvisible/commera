# //// Neoffice — added file (no upstream equivalent)
"""The customer behind a buyer: the one an ERP already holds, a guest's, a contact of a company."""

import frappe.defaults
from frappe import _
from frappe.utils import cstr, flt

from commera import shop
from commera.customers import party as upstream

# Cash on delivery is not offered (Jérémy, 2026-12-22: the payment board has seven methods, not this one).
# Its code and its settings stay; True offers it again where `cod_enabled` is ticked.
CASH_ON_DELIVERY_OFFERED = False

# Codes per address and hour: rotating IP addresses cannot renew the guess budget at will.
MAX_OTP_SENDS_PER_HOUR = 10
OTP_SEND_WINDOW_SECONDS = 60 * 60

# neoffice_theme.users: the addresses taken off the portal users of a Customer, one per line. Absent without the theme.
TAKEN_BACK_FIELD = "neo_portal_taken_back"

# Where goods go or an invoice is sent. A lead, an opportunity or a prospect is none: ERPNext leaves them on the address
# of the customer they became.
ADDRESS_PARTIES = ("Customer", "Supplier", "Company", "Warehouse")


# See CASH_ON_DELIVERY_OFFERED
def offers_cash_on_delivery() -> bool:
	return CASH_ON_DELIVERY_OFFERED


def get_otp_sends_key(email: str) -> str:
	return f"otp_sends:{cstr(email).strip().lower()}"


def count_otp_send(email: str) -> None:
	"""One more code for this address, however many IP addresses ask. Refused past MAX_OTP_SENDS_PER_HOUR."""
	key = frappe.cache.make_key(get_otp_sends_key(email))
	sends = frappe.cache.incrby(key, 1)
	if sends == 1:
		frappe.cache.expire(key, OTP_SEND_WINDOW_SECONDS)
	if sends > MAX_OTP_SENDS_PER_HOUR:
		frappe.throw(
			_("Too many sign-in codes were requested for this address. Please try again later."),
			frappe.RateLimitExceededError,
		)


# Added function.
def get_new_customer_group() -> str:
	"""The group a customer who signs up or orders joins: the one of the shop he is in, else the store's."""
	return shop.get_new_account_group() or upstream.get_default_customer_group()


# Added functions. A new Quotation takes the customer group and the territory the site gives by default, whoever buys:
# a Pricing Rule for the resellers never reached their cart.
def get_buyer_ranks(customer: str | None) -> dict:
	"""The group and the territory of a buyer, for the ERP's rules: the customer's own, or for a visitor those of the
	customer their order will make (create_party)."""
	fields = ["customer_group", "territory"]
	if customer:
		return frappe.get_cached_value("Customer", customer, fields, as_dict=True) or dict.fromkeys(fields)
	return {"customer_group": get_new_customer_group(), "territory": upstream._get_default_territory()}


def fill_lines(quotation) -> None:
	"""What a rule on several articles reads on every line while ERPNext has filled the first ones only: the group and the brand,
	and the quantity in the unit of the stock, which it otherwise takes from the line it is at."""
	from erpnext.stock.get_item_details import get_conversion_factor

	for row in quotation.items:
		if not row.item_code or row.is_free_item:
			continue
		item = frappe.get_cached_doc("Item", row.item_code)
		# Never what a new line says: Frappe gives it the group the site proposes, which ERPNext trusts beside a brand.
		row.item_group, row.brand = item.item_group, item.brand
		row.uom = row.uom or item.sales_uom or item.stock_uom
		if not flt(row.conversion_factor):
			row.conversion_factor = get_conversion_factor(row.item_code, row.uom).get("conversion_factor")
		row.stock_qty = flt(row.qty) * flt(row.conversion_factor)


def is_new(row, price_list: str, prices) -> bool:
	"""Upstream leaves the sale list to ERPNext, which reads it once it has weighed its rules: one from an amount compared a new
	line with 0. A line another app sells at 0 keeps its 0."""
	return price_list != prices.sale_price_list or row.price_list_rate is None


def set_buyer_ranks(quotation) -> None:
	"""A visitor who asks for a quote is a Lead: they read the prices of the page as a visitor."""
	customer = quotation.party_name if quotation.quotation_to == "Customer" else None
	quotation.update(get_buyer_ranks(customer))


# Added function. Frappe 16 makes a user's Contact when the user is saved; our Frappe 15 only
# updates a Contact that exists, so a colleague who joins a company's Customer has none and the address step
# of the checkout had no Contact to fill. ERPNext then wants that Contact linked to the Customer of the cart,
# which the colleague reaches as one of its portal users (the same link add_portal_user_after_linking_contacts
# writes for the Contacts the site already has). To remove once the fleet runs Frappe 16.
def get_or_create_user_contact(email: str | None, customer: str | None = None) -> str | None:
	"""The Contact written on an email, made for the user of that email when the site has none, and linked to
	the Customer the user is a portal user of."""
	if not email:
		return None
	# found first, made only for a user, then linked to the Customer the user is a portal user of.
	user = upstream.get_user_by_email(email)
	contact_name = get_contact_still_theirs(email)
	if not contact_name:
		if not user:
			return None
		user_doc = frappe.get_cached_doc("User", user)
		contact = frappe.new_doc("Contact")
		contact.update(
			{
				"first_name": user_doc.first_name or email,
				"last_name": user_doc.last_name,
				"user": user,
				"email_ids": [{"email_id": email, "is_primary": 1}],
			}
		)
		contact.flags.ignore_mandatory = True
		contact.insert(ignore_permissions=True, set_name=upstream.get_long_contact_name(contact))
		contact_name = contact.name
	if customer and user and frappe.db.exists("Portal User", {"parent": customer, "user": user}):
		contact_doc = frappe.get_doc("Contact", contact_name, for_update=True)
		if not contact_doc.has_link("Customer", customer):
			contact_doc.append("links", {"link_doctype": "Customer", "link_name": customer})
			contact_doc.save(ignore_permissions=True)
	return contact_name


def get_contact_still_theirs(email: str) -> str | None:
	"""Not the one of a customer that took them off: the checkout writes their name and their phone on it."""
	for contact in frappe.get_all("Contact", filters={"email_id": email}, pluck="name"):
		link = {"parenttype": "Contact", "parent": contact, "link_doctype": "Customer"}
		customers = frappe.get_all("Dynamic Link", filters=link, pluck="link_name")
		if not any(is_taken_off(customer, email) for customer in customers):
			return contact
	return None


# Added functions. The office files one address for two customers, or ties a second one to it later: changed or deleted by
# the buyer of one, it moved the delivery of the other.
def is_also_somebody_elses(address: str, doctype: str, name: str) -> bool:
	"""Whether an address of this party is of another one as well."""
	links = {"parenttype": "Address", "parent": address, "link_doctype": ("in", ADDRESS_PARTIES)}
	parties = frappe.get_all(
		"Dynamic Link", filters=links, fields=["link_doctype", "link_name"], as_list=True
	)
	return any((party, cstr(of).lower()) != (doctype, name.lower()) for party, of in parties)


def validate_address_is_theirs_alone(address: str) -> None:
	party = upstream.get_party(create=False)
	if is_also_somebody_elses(address, party.doctype, party.name):
		frappe.throw(_("This address is also used by another account: please contact us to change it."))


# Upstream returns any Customer whose Contact carries the email: a guest got its prices and
# address book. An unverified email now reaches only a record a guest checkout made (is_guest_record).
def get_customer_contacts(email: str) -> list[tuple[str, str]]:
	"""Every (Customer, Contact) an email is written on."""
	contact_names = frappe.get_all(
		"Contact Email", filters={"email_id": email, "parenttype": "Contact"}, pluck="parent"
	)
	# an empty list, where upstream returns None.
	if not contact_names:
		return []

	# every link, oldest first: upstream kept the first one found.
	links = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Contact", "parent": ("in", contact_names), "link_doctype": "Customer"},
		fields=["link_name", "parent"],
		order_by="creation",  # oldest first (upstream: limit=1, the first link found)
	)
	# a list, so the callers choose which customer the email may reach.
	return [(link.link_name, link.parent) for link in links]


def is_guest_record(customer: str) -> bool:
	"""Made by a guest checkout, and no account yet: the only record an unverified email may reach. One whose buyer
	was taken off has been somebody's account, so it is none any more."""
	return (
		bool(frappe.db.get_value("Customer", customer, upstream.GUEST_CHECKOUT_FIELD))
		and not frappe.db.exists("Portal User", {"parent": customer})
		and not get_buyers_taken_off(customer)
	)


# Upstream closes a wholesale account alone (`commera_b2b_status`). Prices also follow a customer's group and their own
# list here, so a buyer taken off any customer stays off: the theme writes who on the Customer.
def is_taken_off(customer: str, user: str) -> bool:
	taken_off = get_buyers_taken_off(customer)
	if not taken_off or cstr(user).strip().lower() in taken_off:
		return bool(taken_off)
	# Nor by another address of the same contact: the theme knows the person.
	if "neoffice_theme" not in frappe.get_installed_apps():
		return False
	from neoffice_theme.users import portal_access_taken_back

	return portal_access_taken_back(customer, user)


def get_party_link(contact, user: str, found):
	"""The link of a contact the shop serves them on: the one `found` upstream, unless the merchant took them off a customer
	of this contact. Then another customer of it, never a supplier: they would be given the purchases of the company."""
	customers = [link for link in contact.links if link.link_doctype == "Customer"]
	kept = [link for link in customers if not is_taken_off(link.link_name, user)]
	if len(kept) == len(customers):
		return found
	return kept[0] if kept else None


def get_buyers_taken_off(customer: str) -> list[str]:
	return cstr(frappe.get_cached_value("Customer", customer, TAKEN_BACK_FIELD)).splitlines()


def get_own_record(email: str) -> str | None:
	"""The customer a person is served on once signed in: the record the ERP held, else the one the guest checkout of this
	email writes on. Two guest records of one email gave the newest to who signed in and the oldest to the next order."""
	if established := get_established_customer(email):
		return established
	guest = get_guest_customer(email)
	return guest[0] if guest else None


# What a guest may reach, and what a signed-in shopper is given first.
def get_guest_customer(email: str) -> tuple[str, str] | None:
	return next((pair for pair in get_customer_contacts(email) if is_guest_record(pair[0])), None)


def get_established_customer(email: str) -> str | None:
	for name, _contact in get_customer_contacts(email):
		if not is_guest_record(name) and not is_taken_off(name, email):
			return name
	return None
