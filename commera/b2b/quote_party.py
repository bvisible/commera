# //// Neoffice — added file (no upstream equivalent): upstream quotes an approved wholesale customer alone.
"""Who a quote is made to: a signed-in shopper's Customer, or a Lead for a visitor (an address anybody can type reaches
nobody's account). The Lead becomes a Customer once the link of the e-mail, which proves the address, accepts."""

from contextlib import contextmanager
from dataclasses import dataclass

import frappe
from frappe import _
from frappe.utils import cstr

from commera import customer_language
from commera.b2b import quote_destination
from commera.b2b.neo_settings import is_reseller
from commera.b2b.quote_access import CONTACT, OWNER
from commera.b2b.settings import get_wholesale_customer
from commera.checkout.guest import is_guest
from commera.customers.addresses import get_untranslated_address_name
from commera.customers.party import (
	GUEST_CHECKOUT_FIELD,
	_get_default_territory,
	get_party,
	get_unreserved_customer_name,
	get_user_email,
)
from commera.neo_core import (
	get_customer_contacts,
	get_established_customer,
	get_guest_customer,
	get_new_customer_group,
)
from commera.platform.session import system_user_session

# On the quotation, kept once the lead is a customer.
LEAD_FIELD = "custom_quote_lead"
CRM_LEAD_FIELD = "custom_quote_crm_lead"
COMPANY_FIELD = "custom_quote_company"
SOURCE_FIELD = "custom_quote_source"


@dataclass
class Requester:
	"""Who asks, and on which record of the ERP the quote is made."""

	doctype: str
	name: str
	email: str
	full_name: str = ""
	company: str = ""
	phone: str = ""
	contact_person: str | None = None
	wholesale: bool = False
	crm_lead: str | None = None

	@property
	def lead(self) -> str | None:
		return self.name if self.doctype == "Lead" else None


def get_requester(contact: dict) -> Requester:
	"""`contact`: full_name, company, email, phone, already checked."""
	return get_visitor(contact) if is_guest() else get_account(contact)


def get_account(contact: dict | None = None) -> Requester:
	"""The signed-in shopper, whatever address they type: the quote is their account's."""
	contact = contact or {}
	customer = get_wholesale_customer()
	wholesale = is_reseller(customer)
	if not wholesale:
		customer = get_party()
		if customer.doctype != "Customer" or customer.disabled:
			raise frappe.PermissionError
	email = get_user_email(frappe.session.user)
	return Requester(
		"Customer",
		customer.name,
		email,
		full_name=contact.get("full_name") or "",
		company=contact.get("company") or "",
		phone=contact.get("phone") or "",
		contact_person=frappe.db.get_value("Contact", {"email_id": email}, "name"),
		wholesale=wholesale,
	)


def get_visitor(contact: dict) -> Requester:
	values = {key: contact.get(key) or "" for key in ("full_name", "company", "phone")}
	if earlier := get_guest_customer(contact["email"]):
		customer, contact_person = earlier
		return Requester("Customer", customer, contact["email"], contact_person=contact_person, **values)
	with system_user_session():
		lead = find_lead(contact["email"]) or make_lead(contact)
	return Requester(
		"Lead",
		lead,
		contact["email"],
		contact_person=get_lead_contact(lead),
		crm_lead=file_in_crm(contact),
		**values,
	)


def write_requester(quotation, requester: Requester, source: str | None) -> None:
	"""Who asked, on the quotation: the person, their company and where they came from."""
	quotation.quotation_to = requester.doctype
	quotation.party_name = requester.name
	quotation.contact_email = requester.email
	quotation.contact_person = requester.contact_person
	if requester.full_name:
		quotation.contact_display = requester.full_name
	if requester.phone:
		quotation.contact_mobile = requester.phone
	quotation.set(COMPANY_FIELD, requester.company or None)
	quotation.set(LEAD_FIELD, requester.lead)
	quotation.set(CRM_LEAD_FIELD, requester.crm_lead)
	quotation.set(SOURCE_FIELD, source)


def split_name(full_name: str) -> tuple[str, str]:
	first, _space, last = full_name.partition(" ")
	return first, last.strip()


@contextmanager
def reads_its_lead(quotation):
	"""Saving a quote made to a lead reads that lead's details, with the rights of whoever saves. The merchant of the
	shop (Commera Admin) may price the quotations and holds no right on the leads: ERPNext reads this one for them."""
	if quotation.quotation_to != "Lead":
		yield
		return
	read = quotation.set_missing_lead_customer_details

	def read_as_the_erp(*args, **kwargs):
		with system_user_session():
			read(*args, **kwargs)

	quotation.set_missing_lead_customer_details = read_as_the_erp
	try:
		yield
	finally:
		del quotation.set_missing_lead_customer_details


def find_lead(email: str) -> str | None:
	return frappe.db.get_value("Lead", {"email_id": email}, "name", order_by="creation asc")


def make_lead(contact: dict) -> str:
	first_name, last_name = split_name(contact["full_name"])
	lead = frappe.new_doc("Lead")
	lead.update(
		{
			"first_name": first_name,
			"last_name": last_name or None,
			"company_name": contact.get("company") or None,
			"email_id": contact["email"],
			"phone": contact.get("phone") or None,
			"lead_owner": "",
		}
	)
	if get_contact(contact["email"]):
		# The ERP makes a Contact with each Lead. A second one with the address of somebody's account would answer for
		# that account from then on (frappe reads the newest): a visitor must not be able to do that.
		lead.create_contact = lambda: None
	lead.insert(ignore_permissions=True)
	return lead.name


def get_contact(email: str) -> str | None:
	return frappe.db.get_value("Contact Email", {"email_id": email, "parenttype": "Contact"}, "parent")


def get_lead_contact(lead: str) -> str | None:
	return frappe.db.get_value(
		"Dynamic Link", {"parenttype": "Contact", "link_doctype": "Lead", "link_name": lead}, "parent"
	)


# The CRM


def crm_installed() -> bool:
	return "crm" in frappe.get_installed_apps() and bool(frappe.db.exists("DocType", "CRM Lead"))


def file_in_crm(contact: dict) -> str | None:
	"""The person's lead in the CRM. A CRM that refuses it (a rule of the merchant's own) never costs the request."""
	if not crm_installed():
		return None
	return quietly("Quote request: the CRM took no lead", find_or_make_crm_lead, contact)


def find_or_make_crm_lead(contact: dict) -> str:
	known = frappe.db.get_value("CRM Lead", {"email": contact["email"]}, "name", order_by="creation asc")
	return known or make_crm_lead(contact)


def make_crm_lead(contact: dict) -> str:
	first_name, last_name = split_name(contact["full_name"])
	lead = frappe.new_doc("CRM Lead")
	lead.update(
		{
			"first_name": first_name,
			"last_name": last_name or None,
			"organization": contact.get("company") or None,
			"email": contact["email"],
			"phone": contact.get("phone") or None,
		}
	)
	lead.insert(ignore_permissions=True)
	return lead.name


def quietly(title: str, act, *args):
	"""Run `act` as the ERP; what fails is undone, logged, and told to nobody on the page."""
	messages = list(frappe.local.message_log)
	frappe.db.savepoint("quote_party")
	try:
		with system_user_session():
			return act(*args)
	except Exception:
		frappe.db.rollback(save_point="quote_party")
		frappe.local.message_log = messages
		frappe.log_error(title, frappe.get_traceback())
		return None


# The acceptance


def is_settled(quotation) -> bool:
	"""Whether the quote is already on the customer who will be billed."""
	return quotation.quotation_to == "Customer" and quotation.flags.quote_access != CONTACT


def settle_customer(quotation) -> None:
	"""The buyer accepts: the quote goes to their customer, made from the lead when they have none."""
	if is_settled(quotation):
		return
	signed_in = quotation.flags.quote_access == CONTACT
	if signed_in:
		party = get_party()
		if party.doctype != "Customer" or party.disabled:
			raise frappe.PermissionError
		customer = party.name
	else:
		customer = find_customer(quotation)
	lead = quotation.party_name if quotation.quotation_to == "Lead" else None
	with system_user_session():
		customer = customer or make_customer(quotation, lead)
		contact = link_contact(quotation, customer)
		quotation.db_set(
			{
				**take_addresses(quotation, customer),
				"quotation_to": "Customer",
				"party_name": customer,
				"customer_name": frappe.db.get_value("Customer", customer, "customer_name"),
				"contact_person": contact,
			},
			update_modified=False,
		)
		if lead:
			frappe.db.set_value("Lead", lead, "status", "Converted")
	if signed_in:
		quotation.flags.quote_access = OWNER
	if crm_lead := quotation.get(CRM_LEAD_FIELD):
		quietly("Quote accepted: the CRM was not told", tell_crm, crm_lead, quotation.name, customer)


def find_customer(quotation) -> str | None:
	"""The customer this lead already became, else the one whose contact has the address the link was sent to."""
	email = quotation.contact_email
	became = frappe.db.get_value("Customer", {"lead_name": quotation.party_name}, "name")
	known = became or get_established_customer(email) or next(iter(get_guest_customer(email) or ()), None)
	if known and frappe.db.get_value("Customer", known, "disabled"):
		frappe.throw(_("This quote cannot be accepted online. Please contact the store."))
	return known


def make_customer(quotation, lead: str) -> str:
	from erpnext.crm.doctype.lead.lead import _make_customer

	customer = _make_customer(lead, ignore_permissions=True)
	customer.customer_group = get_new_customer_group()
	customer.territory = customer.territory or _get_default_territory()
	# As for an order placed without an account: the record its next order without an account goes to (core.py).
	customer.set(GUEST_CHECKOUT_FIELD, 1)
	customer.flags.ignore_mandatory = True
	if not customer.get("language"):
		customer_language.stamp(customer)
	customer.insert(
		ignore_permissions=True, set_name=get_unreserved_customer_name(cstr(customer.customer_name))
	)
	return customer.name


def link_contact(quotation, customer: str) -> str:
	"""The Contact of the address the link was sent to, on the customer."""
	email = quotation.contact_email
	linked = next((contact for name, contact in get_customer_contacts(email) if name == customer), None)
	if linked:
		return linked
	if name := get_contact(email):
		contact = frappe.get_doc("Contact", name)
	else:
		first_name, last_name = split_name(cstr(quotation.contact_display) or email)
		contact = frappe.new_doc("Contact")
		contact.update({"first_name": first_name, "last_name": last_name or None})
		contact.append("email_ids", {"email_id": email, "is_primary": 1})
		contact.flags.ignore_mandatory = True
	contact.append("links", {"link_doctype": "Customer", "link_name": customer})
	contact.save(ignore_permissions=True)
	return contact.name


def take_addresses(quotation, customer: str) -> dict:
	"""A quote is priced for its addresses: they go with it to the customer who accepts, or it could not be paid. Copied:
	a customer changes the addresses of their account, and these are on somebody else's record."""
	quoted = {field: quotation.get(field) for field in ("customer_address", "shipping_address_name")}
	for field in (quote_destination.SHIPPING_FIELD, quote_destination.BILLING_FIELD):
		if frappe.db.exists("Address", quotation.get(field)):
			quoted[field] = quotation.get(field)
	copies = {name: copy_address(name, customer) for name in set(quoted.values()) if name}
	return {field: copies[name] for field, name in quoted.items() if name}


def copy_address(name: str, customer: str) -> str:
	address = frappe.get_doc("Address", name)
	if address.has_link("Customer", customer):
		return name
	copy = frappe.copy_doc(address)
	copy.set("links", [{"link_doctype": "Customer", "link_name": customer}])
	copy.update({"is_primary_address": 0, "is_shipping_address": 0})
	copy.flags.ignore_validate = True  # as it was quoted
	copy.insert(ignore_permissions=True, set_name=get_untranslated_address_name(copy))
	return copy.name


def tell_crm(crm_lead: str, quotation: str, customer: str) -> None:
	frappe.get_doc("CRM Lead", crm_lead).add_comment(
		"Comment", _("Quote {0} accepted. Customer: {1}").format(quotation, customer)
	)


# What the merchant reads


def describe_buyer(quotation) -> dict:
	"""The buyer of the merchant's page: who asked, their lead, and the customer whose address was typed."""
	new = quotation.quotation_to == "Lead"
	name = cstr(quotation.contact_display)
	company = cstr(quotation.get(COMPANY_FIELD)) or (cstr(quotation.customer_name) if not new else "")
	known = get_known_customer(quotation) if new else None
	return {
		"name": name,
		"company": company if company != name else "",
		"email": cstr(quotation.contact_email),
		"phone": cstr(quotation.contact_mobile),
		"is_new": new and not known,
		"known_customer": known,
		"lead": describe_lead(quotation, name, company),
	}


def get_known_customer(quotation) -> dict | None:
	email = quotation.contact_email
	name = frappe.db.get_value("Customer", {"lead_name": quotation.party_name}, "name") or (
		get_established_customer(email) if email else None
	)
	return {"name": name, "title": frappe.db.get_value("Customer", name, "customer_name")} if name else None


def describe_lead(quotation, name: str, company: str) -> dict | None:
	"""The lead and, for whoever may read it, where it opens: the CRM's page where there is a CRM."""
	for doctype, fieldname, path in (
		("CRM Lead", CRM_LEAD_FIELD, "/crm/leads"),
		("Lead", LEAD_FIELD, "/app/lead"),
	):
		lead = quotation.get(fieldname)
		if not lead or (doctype == "CRM Lead" and not crm_installed()) or not frappe.db.exists(doctype, lead):
			continue
		may_open = frappe.has_permission(doctype, "read", lead)
		return {
			"title": ", ".join(part for part in (name, company if company != name else "") if part),
			"link": f"{path}/{lead}" if may_open else None,
		}
	return None
