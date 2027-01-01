# //// Neoffice — added file (no upstream equivalent): a visitor, or a signed-in customer, asks for a business account.
"""A shop for businesses opens its accounts on request. The request itself is filed by the Neoffice theme (it keeps
the commercial register lookup and tells the shop's team), so the shop offers the form only where the theme is there."""

import frappe

from commera.platform.roles import has_app_permission

THEME_APP = "neoffice_theme"
# Whom the shop wants told of a request (a custom field of Commera Settings, read by the theme when one is filed). Left empty,
# a request goes where the shop's other notices go (shop_notices.py).
ADDRESSES_FIELD = "custom_account_request_emails"


def theme_installed() -> bool:
	return THEME_APP in frappe.get_installed_apps()


def can_request_account() -> bool:
	"""A visitor may ask for a business account where something files and answers the request."""
	return theme_installed()


def read_contact_address() -> str | None:
	"""The address the contact form writes to: the shop is told there while it has chosen no other."""
	if not theme_installed():
		return None
	from neoffice_theme.website_messages import owner_address

	return owner_address() or None


def announce_customer_request(customer) -> None:
	"""A signed-in customer asks for a business account: the shop hears of it at the addresses and by the bell of a
	visitor's request, and opens it in the same list. A notice that fails never costs the request."""
	if not theme_installed():
		return
	try:
		from neoffice_theme.b2b_requests import announce_customer_application

		from commera.commera_b2b.account_requests import CUSTOMER, get_page

		announce_customer_application(
			customer=customer.name,
			company_name=customer.commera_b2b_company_name,
			email=frappe.session.user,
			path=get_page(f"{CUSTOMER}:{customer.name}"),
			may_open=has_app_permission,
		)
	except Exception:
		frappe.log_error("Business account request: the shop was not told", frappe.get_traceback())
		frappe.clear_messages()
