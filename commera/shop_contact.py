# //// Neoffice — added file (no upstream equivalent)
"""Whom a shopper writes to: the one answer of every page (a price on request, a closed cart, the API page, an order).

The contact set in the shop, else its company's email and phone, else the contact page: a shop that filled in nothing
told its visitors to get in touch, and gave no way to."""

from urllib.parse import quote

import frappe
from frappe.utils import cstr

from commera.localization import url as localized_url
from commera.platform.store_config import get_store_company
from commera.storefront.shop_pages import get_page_url

# A page of the merchant's own, the first published one of these addresses.
CONTACT_ROUTES = ("contact", "contact-us", "support", "help", "pages/contact", "pages/contact-us")
NATIVE_PAGE = "contact"


def get_contact() -> dict:
	"""`page` only when there is neither an email nor a phone."""
	own_email, own_phone = read("Commera Settings", "Commera Settings", ("contact_email", "contact_phone"))
	company = get_store_company()
	firm_email, firm_phone = read("Company", company, ("email", "phone_no")) if company else (None, None)
	email = own_email or firm_email
	# A shop that gives its email and no number does not want to be called: its company's is not given away.
	phone = own_phone or (None if own_email else firm_phone)
	return {"email": email, "phone": phone, "page": None if email or phone else get_contact_page()}


def read(doctype: str, name: str, fields: tuple) -> list:
	values = frappe.get_cached_value(doctype, name, fields) or [None] * len(fields)
	return [cstr(value).strip() or None for value in values]


def get_contact_page() -> str | None:
	"""None when the merchant switched the site's contact page off and wrote no other."""
	published = set(
		frappe.get_all("Shop Web Page", {"published": 1, "route": ("in", CONTACT_ROUTES)}, pluck="route")
	)
	route = next((route for route in CONTACT_ROUTES if route in published), None)
	if route:
		return localized_url(get_page_url(route))
	return localized_url(f"/{NATIVE_PAGE}") if answers_natively() else None


def answers_natively() -> bool:
	if not frappe.db.get_single_value("Contact Us Settings", "is_disabled"):
		return True
	pages = [name for name in ("Web Page", "Builder Page") if frappe.db.exists("DocType", name)]
	return any(frappe.db.exists(doctype, {"route": NATIVE_PAGE, "published": 1}) for doctype in pages)


def get_contact_link(subject: str | None = None) -> str | None:
	"""One link for a button: write, else call, else the contact page."""
	contact = get_contact()
	if contact["email"]:
		return f"mailto:{contact['email']}" + (f"?subject={quote(subject)}" if subject else "")
	return f"tel:{contact['phone']}" if contact["phone"] else contact["page"]
