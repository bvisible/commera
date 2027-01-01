# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

from functools import partial
from urllib.parse import quote

import frappe
from frappe.rate_limiter import rate_limit
from frappe.utils import get_url

# //// Neoffice — is_available, for the rules of every method at once
from commera.api.admin.integrations import (
	describe_integration,
	is_available,
	save_integration,
	test_integration,
)
from commera.commera_b2b.method_display import sort_integrations  # //// Neoffice
from commera.commera_b2b.method_rules import read_method_rules, write_method_rules  # //// Neoffice
from commera.commera_payment_gateways.connectors import get_connector_class, get_connector_doctypes
from commera.commera_payment_gateways.payment_modes import add_payment_mode
from commera.commera_payment_gateways.readiness import get_gateway_activity, get_mpesa_readiness
from commera.commera_swiss_payments.accounting import wire_clearing_account  # //// Neoffice
from commera.platform.roles import COMMERA_ADMIN  # //// Neoffice
from commera.platform.session import system_user_session  # //// Neoffice

# //// Neoffice — the modes with no provider: no credential to protect.
OFFLINE_SLUGS = ("transfer_before_shipping", "on_account", "pay_at_pickup")
PROFILE_DOCTYPE = "Payment Gateway Profile"
PROFILE_SETTINGS_FIELDNAME = "gateway_settings"
WEBHOOK_PATH = "/api/method/commera.commera_payment_gateways.api.handle_webhook?gateway={profile}"
CONFIRMATION_PATH = "/account/orders/confirmation"
CHECKOUT_PATH = "/cart/checkout"
RETURN_PATHS = {
	"success_url": CONFIRMATION_PATH,
	"authorised_url": CONFIRMATION_PATH,
	"failure_url": CHECKOUT_PATH,
	"declined_url": CHECKOUT_PATH,
	"cancelled_url": CHECKOUT_PATH,
}
GATEWAY_EXTRAS = {
	# //// Neoffice — PayPal's keys are tried when the line is turned on, and when they change.
	"PayPal Gateway Settings": {"verified_fields": ("client_id", "client_secret", "mode")},
	"Mpesa Gateway Settings": {
		"verified_fields": ("consumer_key", "consumer_secret", "test_mode"),
		"readiness": get_mpesa_readiness,
	},
}


def add_gateway_payment_mode(integration):
	"""ERPNext refuses to post a Payment Entry for a gateway with no matching Mode of Payment."""
	add_payment_mode(integration["label"], "Bank")


def add_gateway_setup(integration):
	# //// Neoffice — a Swiss provider's money goes to its own clearing account, not to the cash account.
	wire_clearing_account(integration["label"])
	add_gateway_payment_mode(integration)
	add_return_urls(integration["settings_doctype"], integration["label"])
	return register_webhook(integration)  # //// Neoffice


# //// Neoffice — PayPal takes its webhook from us, so the merchant has two keys to paste and no webhook to add by hand.
def register_webhook(integration) -> str | None:
	settings = frappe.get_single(integration["settings_doctype"])
	if not hasattr(settings, "register_webhook"):
		return None
	return settings.register_webhook(
		get_url(WEBHOOK_PATH.format(profile=quote(integration["label"], safe="")))
	)


def get_return_urls(settings_doctype: str, label: str | None = None) -> dict:
	meta = frappe.get_meta(settings_doctype)
	defaults = {
		fieldname: get_url(path) for fieldname, path in RETURN_PATHS.items() if meta.has_field(fieldname)
	}
	if label and meta.has_field("callback_url"):
		defaults["callback_url"] = get_url(WEBHOOK_PATH.format(profile=quote(label, safe="")))
	return defaults


def add_return_urls(settings_doctype: str, label: str | None = None):
	settings = frappe.get_single(settings_doctype)
	updates = {
		fieldname: url
		for fieldname, url in get_return_urls(settings_doctype, label).items()
		if not settings.get(fieldname)
	}
	meta = frappe.get_meta(settings_doctype)
	# Gateways that send their callback URL per request need a secret ready without manual webhook setup.
	if (
		meta.has_field("callback_url")
		and meta.has_field("webhook_secret")
		and not settings.get_password("webhook_secret", raise_exception=False)
	):
		updates["webhook_secret"] = frappe.generate_hash(length=32)

	if not updates:
		return

	settings.update(updates)
	settings.save()


def get_payment_registry():
	return [get_payment_entry(settings_doctype) for settings_doctype in get_connector_doctypes()]


def get_payment_entry(settings_doctype: str) -> dict:
	connector = get_connector_class(settings_doctype)
	label = connector.label or settings_doctype
	try:
		has_callback_url = bool(frappe.get_meta(settings_doctype).has_field("callback_url"))
	except frappe.DoesNotExistError:
		has_callback_url = False
	offline = frappe.scrub(label) in OFFLINE_SLUGS  # //// Neoffice — see "offline" below
	return {
		"kind": "payment",
		"slug": frappe.scrub(label),
		"label": label,
		"blurb": connector.description,
		"settings_doctype": settings_doctype,
		"docs_url": connector.docs_url,
		"logo": connector.logo,
		"profile_doctype": PROFILE_DOCTYPE,
		"profile_settings_fieldname": PROFILE_SETTINGS_FIELDNAME,
		# //// Neoffice — no address to copy for the Swiss gateways (called back on the payments app's webhooks) nor for
		# one that adds its webhook itself; upstream's own rule (callback_url, sent per request) still applies.
		"webhook_path": None
		if has_callback_url
		or hasattr(connector, "register_webhook")
		or not getattr(connector, "commera_webhook", True)
		else WEBHOOK_PATH,
		"on_enable": add_gateway_setup,
		"field_defaults": partial(get_return_urls, label=label),
		# //// Neoffice — a mode with no secret: the shop's admin fills its card in, and it calls nobody back, so no
		# //// callback line and no error log link.
		"offline": offline,
		"activity": None if offline else partial(get_gateway_activity, label),
		# ////
		"offers_connection_test": True,
		**GATEWAY_EXTRAS.get(settings_doctype, {}),
	}


def get_payment_integration(slug: str):
	for integration in get_payment_registry():
		if integration["slug"] == slug:
			return integration

	frappe.throw(frappe._("Unknown payment gateway {0}").format(slug))


@frappe.whitelist()
@frappe.read_only()
def get_payment_integrations():
	"""Every gateway the store can offer, whether it is live, and the fields behind its dialog."""
	# //// Neoffice — the shop's admin reads them too (describe_integration hands them no setting).
	frappe.only_for(("System Manager", COMMERA_ADMIN))

	return [describe_integration(one) for one in sort_integrations(get_payment_registry())]  # //// Neoffice


@frappe.whitelist(methods=["POST"])
def save_payment_integration(slug: str, enabled: int | str, values: dict | str | None = None):
	"""Save one gateway's credentials and turn it on or off. Returns the refreshed card."""
	# //// Neoffice — the shop's admin turns on and off the two modes that hold no secret (a transfer, an
	# //// invoice on account), as Jérémy decided on 2026-12-17; a gateway's credentials stay the system manager's.
	if slug in OFFLINE_SLUGS:
		frappe.only_for(("System Manager", COMMERA_ADMIN))
		with system_user_session():
			return save_integration(
				get_payment_integration(slug), enabled, frappe.parse_json(values) if values else {}
			)
	frappe.only_for("System Manager")

	return save_integration(
		get_payment_integration(slug), enabled, frappe.parse_json(values) if values else {}
	)


# //// Neoffice — the shop's rules of a method (shops, customer groups, surcharge, terms, age), for the shop's
# //// admin too and for every method, gateways included: its keys are neither read nor written.
@frappe.whitelist()
def get_payment_method_rules(slug: str) -> dict:
	"""What a method is offered to, costs and asks, and what the merchant may choose from."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))
	return read_method_rules(get_payment_integration(slug)["settings_doctype"])


# //// Neoffice — the list of the methods shows the rules of each: one read instead of one per line.
@frappe.whitelist()
def get_payment_methods_rules() -> dict:
	"""The rules of every method whose app is installed, by slug."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))
	return {
		integration["slug"]: read_method_rules(integration["settings_doctype"])
		for integration in get_payment_registry()
		if is_available(integration)
	}


@frappe.whitelist(methods=["POST"])
def save_payment_method_rules(slug: str, rules: dict | str) -> dict:
	"""Save the rules of one method, those given only. Returns them as they stand."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))
	settings_doctype = get_payment_integration(slug)["settings_doctype"]
	write_method_rules(settings_doctype, frappe.parse_json(rules))
	return read_method_rules(settings_doctype)


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=5, seconds=60)
def test_payment_integration(slug: str, values: dict | str | None = None):
	"""Test the typed keys with the gateway without saving them."""
	frappe.only_for("System Manager")

	return test_integration(get_payment_integration(slug), frappe.parse_json(values) if values else {})
