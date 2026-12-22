# //// Neoffice — added file (no upstream equivalent). The customer's side of the partner API: ask, make the key.
"""The customer's side of the partner API: ask for an access, make the key (shown once, replaced by the next) and take it
back. Identity comes from the session; the secret comes back once, in the answer that makes the key."""

import frappe
from frappe import _

from commera.b2b.settings import get_buyer_customer
from commera.commera_b2b.partner_api import access


def own_customer() -> str:
	customer = get_buyer_customer()
	if not customer:
		raise frappe.PermissionError
	return customer.name


def require_enabled() -> None:
	if not access.enabled():
		frappe.throw(_("The partner API is not open on this shop."))


def state(customer: str, key: str | None = None) -> dict:
	made = {
		"enabled": access.enabled(),
		"access": access.describe(customer),
		"base_url": frappe.utils.get_url("/partner/v1"),
		"contract_url": frappe.utils.get_url("/partner/v1/openapi.yaml"),
	}
	if key:
		made["key"] = key
	return made


@frappe.whitelist(methods=["GET"])
def get_partner_access() -> dict:
	return state(own_customer())


@frappe.whitelist(methods=["POST"])
def request_partner_access(use_case: str | None = None, expected_volume: str | None = None) -> dict:
	customer = own_customer()
	require_enabled()
	access.request(customer, frappe.session.user, use_case, expected_volume)
	return state(customer)


@frappe.whitelist(methods=["POST"])
def create_partner_key() -> dict:
	"""Make a key and give it, once. The one it replaces stops working at this moment."""
	customer = own_customer()
	require_enabled()
	return state(customer, access.new_key(customer))


@frappe.whitelist(methods=["POST"])
def delete_partner_key() -> dict:
	customer = own_customer()
	access.revoke_key(customer)
	return state(customer)
