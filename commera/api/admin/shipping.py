# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe

from commera.api.admin.integrations import describe_integration, save_integration
from commera.platform.roles import COMMERA_ADMIN  # //// Neoffice
from commera.shipping.providers import OFFLINE_SETTINGS_DOCTYPE, get_provider_class, get_provider_doctypes
from commera.shipping.swiss_post import SETTINGS_DOCTYPE as SWISS_POST  # //// Neoffice

PROFILE_DOCTYPE = "Shipping Provider Profile"
PROFILE_SETTINGS_FIELDNAME = "provider_settings"
WEBHOOK_PATH = "/api/v2/method/commera.shipping.webhook.handle?provider={profile}"


def get_shipping_registry():
	return [
		get_shipping_entry(settings_doctype)
		for settings_doctype in get_provider_doctypes()
		# //// Neoffice — Swiss Post has a card of its own (api/admin/swiss_post.py): two accounts, prices and a label size.
		if settings_doctype not in (OFFLINE_SETTINGS_DOCTYPE, SWISS_POST)
	]


def get_shipping_entry(settings_doctype: str) -> dict:
	provider_class = get_provider_class(settings_doctype)
	label = provider_class.label or settings_doctype
	return {
		"kind": "shipping",
		"slug": frappe.scrub(label),
		"label": label,
		"blurb": provider_class.blurb,
		"settings_doctype": settings_doctype,
		"docs_url": provider_class.docs_url,
		"logo": provider_class.logo,
		"profile_doctype": PROFILE_DOCTYPE,
		"profile_settings_fieldname": PROFILE_SETTINGS_FIELDNAME,
		"webhook_path": WEBHOOK_PATH,
	}


def get_shipping_integration(slug: str):
	for integration in get_shipping_registry():
		if integration["slug"] == slug:
			return integration

	frappe.throw(frappe._("Unknown shipping provider {0}").format(slug))


@frappe.whitelist()
@frappe.read_only()
def get_shipping_integrations():
	"""Every carrier the store can ship with, whether it is live, and the fields behind its dialog."""
	# //// Neoffice — the shop's admin reads them too (describe_integration hands them no setting).
	frappe.only_for(("System Manager", COMMERA_ADMIN))

	return [describe_integration(integration) for integration in get_shipping_registry()]


@frappe.whitelist(methods=["POST"])
def save_shipping_integration(slug: str, enabled: int | str, values: dict | str | None = None):
	"""Save one carrier's credentials and turn it on or off. Returns the refreshed card."""
	frappe.only_for("System Manager")

	return save_integration(
		get_shipping_integration(slug), enabled, frappe.parse_json(values) if values else {}
	)
