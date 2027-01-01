# //// Neoffice — added file (no upstream equivalent): upstream's buyer has an address book, and asks for another quote.
"""The address a quote was not made for. The buyer gives it on the quote's page: it is kept there, told to the shop, and
the revised quote is made for it. Refused only, it would be lost, and the revised quote refused the same way."""

import frappe
from erpnext.accounts.party import render_address
from frappe import _
from frappe.utils import cstr

from commera.localization import street
from commera.shop_notices import in_team_language

SHIPPING_FIELD = "custom_quote_asked_shipping"
BILLING_FIELD = "custom_quote_asked_billing"
PRICED_FIELD = "custom_quote_priced_country"


def keep_priced_country(quotation, method=None) -> None:
	"""Sent, the quote is priced for the address it has, if any: the one a buyer gives later is not that one."""
	address = quotation.shipping_address_name or quotation.customer_address
	country = frappe.db.get_value("Address", address, "country") if address else None
	quotation.set(PRICED_FIELD, country)


def ask_for(quotation, shipping: str, billing: str) -> None:
	country = frappe.db.get_value("Address", shipping, "country")
	# A corrected street is not told twice: the shop opens the quote and reads the last one.
	is_known = country == get_asked_country(quotation)
	quotation.db_set({SHIPPING_FIELD: shipping, BILLING_FIELD: billing}, update_modified=False)
	if is_known:
		return
	try:
		tell_the_shop(quotation, shipping, country)
	except Exception:
		# The address is kept: a mail server that refuses must not make the buyer type it again.
		frappe.log_error("Quote: the shop was not told of another address", frappe.get_traceback())
		frappe.clear_messages()


def get_forgotten(quotation) -> dict:
	"""The fields that forget the address asked for: who pays takes the one of the quote."""
	return {SHIPPING_FIELD: None, BILLING_FIELD: None} if quotation.get(SHIPPING_FIELD) else {}


@in_team_language()
def tell_the_shop(quotation, shipping: str, country: str) -> None:
	from commera.b2b import quote_requests

	revise = _("The quote {0} was not made for this address. Revise it: the new version takes it.")
	quote_requests.notify_owners(
		quotation,
		_("{0} asks for a delivery to {1}").format(quote_requests.get_who(quotation), _(country)),
		[", ".join(get_lines(shipping)), revise.format(quotation.name)],
		_("Open the quote"),
	)


def forget(quotation) -> None:
	if values := get_forgotten(quotation):
		quotation.db_set(values, update_modified=False)


def get_asked(quotation) -> dict[str, str]:
	"""{field of the quotation: address}, empty once one of them is gone."""
	asked = {
		"shipping_address_name": quotation.get(SHIPPING_FIELD),
		"customer_address": quotation.get(BILLING_FIELD) or quotation.get(SHIPPING_FIELD),
	}
	return asked if all(name and frappe.db.exists("Address", name) for name in asked.values()) else {}


def get_asked_country(quotation) -> str | None:
	if not (asked := get_asked(quotation)):
		return None
	return frappe.db.get_value("Address", asked["shipping_address_name"], "country")


def is_asked_elsewhere(quotation, address: str) -> bool:
	"""Two quotes of one buyer share the address they typed twice."""
	return any(
		frappe.db.exists("Quotation", {field: address, "name": ("!=", quotation.name)})
		for field in (SHIPPING_FIELD, BILLING_FIELD)
	)


def get_asked_lines(quotation) -> list[str] | None:
	asked = get_asked(quotation)
	return get_lines(asked["shipping_address_name"]) if asked else None


def get_lines(address: str) -> list[str]:
	doc = frappe.get_doc("Address", address)
	return [line for line in (cstr(doc.address_title), *street.get_address_lines(doc)) if line]


def move_to_asked_address(quotation, revised) -> bool:
	"""The revised quote, not saved yet, takes the address asked for on the one it replaces."""
	from commera.checkout.paid_checkout import ADDRESS_TEXT

	asked = get_asked(quotation)
	for field, name in asked.items():
		revised.update({field: name, ADDRESS_TEXT[field]: render_address(name, check_permissions=False)})
	return bool(asked)
