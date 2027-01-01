# //// Neoffice — added file (no upstream equivalent)
"""The « La Poste » card of the shop's delivery settings: its two accounts, its prices and the size of its labels.

The accounts are the ERP's own (swisspost_barcode), so the desk and the shop share them. A secret is written and never read
back, and an account Swiss Post refuses is not kept."""

import frappe
from frappe import _
from frappe.utils.data import cstr, now_datetime

from commera.platform.session import system_user_session
from commera.platform.store_config import get_store_company
from commera.shipping import swiss_post
from commera.shipping.utils import get_address_payload

REQUIRED = {
	swiss_post.PARCEL: ("licence", "client_identifier", "client_secret"),
	swiss_post.STAMP: ("user", "password"),
}
INTERFACES = ("DCAPI", "WEDEC")


def read_card() -> dict | None:
	"""None where the ERP has no Swiss Post app: the card is not shown."""
	if not swiss_post.is_installed():
		return None
	settings = swiss_post.get_settings()
	return {
		"parcel": describe_account(swiss_post.PARCEL, settings),
		"stamp": describe_account(swiss_post.STAMP, settings),
		"currency": swiss_post.CURRENCY,
		"prices": [
			{**swiss_post.describe_service(service), "tiers": swiss_post.get_price_tiers(service)}
			for service in swiss_post.SERVICES
		],
		"has_own_prices": bool(swiss_post.get_own_prices()),
		"label_size": settings.label_size or swiss_post.DEFAULT_LABEL_SIZE,
		"label_sizes": swiss_post.LABEL_SIZES,
	}


def describe_account(kind: str, settings) -> dict | None:
	account = swiss_post.get_account(kind)
	if not account:
		return None
	checked_at = settings.get(f"{kind}_checked_at")
	described = {"checked_at": cstr(checked_at) if checked_at else None}
	if kind == swiss_post.PARCEL:
		return {**described, "number": mask(account.licence), "interface": account.interface or "WEDEC"}
	return {**described, "number": mask(account.user), "for_real": account.environment == "Production"}


def mask(number: str | None) -> str:
	"""60••••42: enough to know one's own account, not enough to use it."""
	number = cstr(number)
	return f"{number[:2]}••••{number[-2:]}" if len(number) > 6 else "••••"


def save_account(kind: str, values: dict) -> dict:
	require_kind(kind)
	account = swiss_post.get_account(kind)
	written = {key: cstr(values.get(key)).strip() for key in REQUIRED[kind]}
	written = {key: value for key, value in written.items() if value}
	# The numbers of a linked account are shown masked: what is left empty is what does not change.
	if not account and len(written) < len(REQUIRED[kind]):
		frappe.throw(_("Fill in every field: Swiss Post gave them to you with the account."))
	if kind == swiss_post.PARCEL and (interface := values.get("interface")):
		if interface not in INTERFACES:
			frappe.throw(_("Unknown Swiss Post interface: {0}").format(cstr(interface)))
		written["interface"] = interface
	if kind == swiss_post.STAMP and not account:
		written.update(get_sender())
	with system_user_session():
		name = swiss_post.get_swiss_post().save_account(kind, account.name if account else None, written)
	frappe.db.set_single_value(swiss_post.SETTINGS_DOCTYPE, f"{kind}_account", name)
	check_account(kind)
	return read_card()


def get_sender() -> dict:
	"""The address a stamp is sent back to: the company's."""
	from frappe.contacts.doctype.address.address import get_company_address

	company = get_store_company()
	address = get_company_address(company).company_address
	payload = get_address_payload(address) if address else {}
	return {
		"company": company,
		"street": cstr(payload.get("line1")),
		"zip": cstr(payload.get("pincode")),
		"city": cstr(payload.get("city")),
	}


def check_account(kind: str) -> dict:
	"""Asks Swiss Post whether it accepts the account. It orders nothing."""
	require_kind(kind)
	account = swiss_post.require_account(kind)
	with system_user_session():
		answer = swiss_post.get_swiss_post().check_account(kind, account.name)
	if not answer.get("success"):
		frappe.throw(_("Swiss Post refuses this account: {0}").format(cstr(answer.get("message"))))
	frappe.db.set_single_value(swiss_post.SETTINGS_DOCTYPE, f"{kind}_checked_at", now_datetime())
	return read_card()


def save_return_licence(licence: str) -> dict:
	"""« 99.01.000567 », beside the account's own licence. It is printed on every label: no secret, unlike the rest."""
	account = swiss_post.require_account(swiss_post.PARCEL)
	with system_user_session():
		kept = swiss_post.get_swiss_post().save_return_licence(account.name, cstr(licence).strip())
	return {"licence": swiss_post.format_return_licence(kept)}


def save_prices(prices: dict) -> dict:
	return save_settings(own_prices=frappe.as_json(prices or {}))


def save_label_size(size: str) -> dict:
	if size not in swiss_post.LABEL_SIZES:
		frappe.throw(_("Unknown label size: {0}").format(cstr(size)))
	return save_settings(label_size=size)


def save_settings(**values) -> dict:
	settings = swiss_post.get_settings()
	settings.update(values)
	settings.save(ignore_permissions=True)
	return read_card()


def require_kind(kind: str) -> None:
	if kind not in REQUIRED:
		frappe.throw(_("Unknown Swiss Post account: {0}").format(cstr(kind)))
