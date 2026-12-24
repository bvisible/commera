# //// Neoffice — added file (no upstream equivalent). The merchant's side of his resellers' catalogues.
"""Open them to all or close them, give, cut and give back one customer's, close a link or stop a feed. Which groups may is
saved with the group (api/admin/wholesale.py). Nothing here says what a reseller sells at."""

import frappe
from frappe.utils import cint

from commera.api.admin.partner_api import check_customer
from commera.api.admin.shops import check_read, check_write
from commera.commera_b2b.reseller_catalogues import CLOSED_SETTING, access, merchant

SETTINGS = "Commera Settings"


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_reseller_catalogue_settings() -> dict:
	check_read()
	frappe.has_permission("Customer", ptype="read", throw=True)
	return merchant.describe_settings()


@frappe.whitelist(methods=["POST"])
def save_reseller_catalogue_settings(enabled: bool | int | str) -> dict:
	"""Off, every link and every feed stops at once; what the resellers made is kept and comes back with the switch."""
	check_write()
	frappe.db.set_single_value(SETTINGS, CLOSED_SETTING, 0 if cint(enabled) else 1)
	frappe.clear_document_cache(SETTINGS, SETTINGS)
	return merchant.describe_settings()


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_customer_catalogues(customer: str) -> dict:
	check_customer(customer, "read")
	return merchant.describe_access(customer)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def list_customer_catalogues(customer: str) -> dict:
	check_customer(customer, "read")
	return merchant.list_everything(customer)


@frappe.whitelist(methods=["POST"])
def give_customer_catalogues(customer: str) -> dict:
	"""To this customer alone, whose group does not have them."""
	check_customer(customer)
	access.give(customer)
	return merchant.describe_access(customer)


@frappe.whitelist(methods=["POST"])
def cut_customer_catalogues(customer: str) -> dict:
	"""Their links and their feeds stop at once. Nothing they made is deleted."""
	check_customer(customer)
	access.cut(customer)
	return merchant.describe_access(customer)


@frappe.whitelist(methods=["POST"])
def restore_customer_catalogues(customer: str) -> dict:
	check_customer(customer)
	access.give_back(customer)
	return merchant.describe_access(customer)


@frappe.whitelist(methods=["POST"])
def close_customer_catalogue_link(customer: str, name: str) -> dict:
	check_customer(customer)
	merchant.close_link(customer, name)
	return merchant.list_everything(customer)


@frappe.whitelist(methods=["POST"])
def stop_customer_catalogue_feed(customer: str, name: str) -> dict:
	check_customer(customer)
	merchant.stop_feed(customer, name)
	return merchant.list_everything(customer)
