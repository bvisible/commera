import frappe
from frappe import _

from commera.checkout.recipients import name_contact  # //// Neoffice
from commera.localization import street  # //// Neoffice — the Swiss address (street.py)
from commera.shipping.providers import get_provider


def get_provider_profile(provider_settings: str) -> str:
	profiles = frappe.get_all(
		"Shipping Provider Profile",
		filters={"provider_settings": provider_settings, "enabled": 1},
		pluck="name",
		limit=1,
	)
	if not profiles:
		frappe.throw(
			_("No enabled Shipping Provider Profile uses {0}.").format(frappe.bold(provider_settings))
		)
	return profiles[0]


def get_address_payload(address_name: str, contact_name: str | None = None) -> dict:
	if not address_name:
		frappe.throw(_("An address is required to quote or book a shipment"))
	address = frappe.get_cached_doc("Address", address_name)
	return {
		**name_contact(address, contact_name),  # //// Neoffice — the name typed for it first, and the company
		# //// Neoffice — the carrier needs the house number on the street line (Swiss address key).
		"line1": street.get_street_line(address),
		"line2": address.address_line2,
		"city": address.city,
		"state": address.state,
		"pincode": address.pincode,
		"country": address.country,
		"phone": address.phone,
		"email": address.email_id,
	}


def get_default_origin(provider: str) -> dict | None:
	address_name = get_provider(provider).get("pickup_address")
	if not address_name:
		return None
	return get_address_payload(address_name)
