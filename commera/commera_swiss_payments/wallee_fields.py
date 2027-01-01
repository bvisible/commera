# //// Neoffice — added file (no upstream equivalent). Wallee's fields drawn in the line of the method, as Stripe's are.
"""Wallee draws its fields on a transaction, so one is opened as soon as the buyer chooses Wallee, and the payment takes it
up. Until then it takes no money (payments, `WalleeWebDriver.open_form`). The browser never names it: it is kept here, by
cart or by invoice.

Wallee is also told who buys and where the goods go: it asked the buyer again for what the checkout had just been told."""

from contextlib import contextmanager

import frappe
from bwh_payments_core.currency import to_minor_units
from frappe import _, _lt
from frappe.utils import get_url
from frappe.utils.data import add_to_date, cstr, get_datetime

from commera.checkout import recipients
from commera.localization.street import get_street_line

REQUEST_DOCTYPE = "Gateway Payment Request"
CHECKOUT_PATH = "/cart/checkout"
KEPT_SECONDS = 24 * 60 * 60


@contextmanager
def opening(request):
	"""While a payment request asks for its session: it is not in the database yet, and the engine tells the gateway too
	little of it."""
	before, frappe.flags.commera_opening_request = frappe.flags.commera_opening_request, request
	try:
		yield
	finally:
		frappe.flags.commera_opening_request = before


def open_fields(gateway, request) -> dict | None:
	"""What the page draws before it has a payment. `request` says the cart or the invoice, and is not saved."""
	provider, transaction = find_open_payment(gateway, request) or (gateway.find_provider(), None)
	if not transaction:
		from payments.drivers.base import IntentRequest
		from payments.drivers.registry import resolve_driver

		with opening(request):
			metadata = gateway.get_intent_metadata(None, request.get_customer_details())
		asked = IntentRequest(
			intent_name="",
			amount=to_minor_units(request.amount, request.currency_code),
			currency=request.currency_code,
			metadata=metadata,
		)
		kept = read_kept(provider, request)
		transaction = resolve_driver(provider, gateway.channel).open_form(asked, kept)
		frappe.cache.set_value(get_key(provider, request), transaction, expires_in_sec=KEPT_SECONDS)
	return read_form("iFrame", transaction, provider)


def find_open_payment(gateway, request) -> tuple[str, str] | None:
	"""The payment left open on this cart or invoice, which Wallee has no way to close: it is the one to finish."""
	left_open = {
		"ref_doctype": request.ref_doctype,
		"ref_docname": request.ref_docname,
		"gateway": request.gateway,
		"status": "Pending",
	}
	intent = frappe.db.get_value(REQUEST_DOCTYPE, left_open, "order_ref")
	if not intent or gateway.get_payment_status(intent) != "Pending":
		return None
	return frappe.db.get_value("Payment Intent", intent, ["provider", "provider_intent_id"])


def get_key(provider: str, request) -> str:
	return f"commera:wallee_fields:{provider}:{request.ref_doctype}:{request.ref_docname}"


def read_kept(provider: str, request) -> str | None:
	return frappe.cache.get_value(get_key(provider, request))


def read_form(mode: str, transaction: str, provider: str) -> dict | None:
	from payments.integrations.wallee import api

	if mode == "Lightbox":
		script = api._lightbox_javascript_url(transaction, provider)
		return {"provider": "wallee", "mode": "lightbox", "script_url": script}
	# The iFrame draws one payment method at a time.
	methods = api._payment_method_configurations(transaction, "IFRAME", provider)
	if not methods:
		return None
	return {
		"provider": "wallee",
		"mode": "iframe",
		"transaction": cstr(transaction),
		"script_url": api._iframe_javascript_url(transaction, provider),
		"methods": [{"id": method["id"], "name": get_title(method)} for method in methods],
	}


# What Wallee tells in English alone. The others are brands, or words the ERP has.
CARD_TITLE = _lt("Credit / Debit Card")


def get_title(method: dict) -> str:
	"""In the buyer's language when the merchant wrote it at Wallee, whose own name for the method is not for a buyer."""
	titles = method.get("resolved_title") or {}
	language = cstr(frappe.local.lang)[:2]
	spoken = [title for locale, title in titles.items() if locale[:2] == language]
	return next(iter(spoken), None) or _(next(iter(titles.values()), None) or cstr(method.get("name")))


def describe_buyer(request, customer: dict) -> dict:
	"""`billing_address` and `shipping_address` in Wallee's words, with what the buyer typed on the checkout."""
	paper = frappe.get_doc(request.ref_doctype, request.ref_docname)
	fields = ["name", "customer_name", "customer_type", "creation"]
	party = frappe.db.get_value("Customer", request.customer_ref, fields, as_dict=True)
	is_known = not paper.get("custom_guest_cart_key") or is_made_for(paper, party)
	company = (
		party.customer_name if is_known and party and party.customer_type in recipients.COMPANIES else None
	)
	name = customer.get("name") or {}
	holder = (cstr(name.get("forenames")), cstr(name.get("surname")))
	if not any(holder):
		holder = split_name(get_guest_name(paper, party), holder)
	told = {"email_address": customer.get("email"), "phone_number": customer.get("phone")}
	billing = told | describe_address(request.customer_address, party, company, holder)
	is_collected = paper.get("custom_is_store_pickup")
	delivery_address = None if is_collected else paper.get("shipping_address_name")
	# Wallee asks for a delivery address even where nothing is sent.
	delivery = (
		told | describe_address(delivery_address, party, company, holder) if delivery_address else billing
	)
	return {
		"billing_address": {key: value for key, value in billing.items() if value},
		"shipping_address": {key: value for key, value in delivery.items() if value},
	}


def describe_address(name: str | None, party, company: str | None, holder: tuple[str, str]) -> dict:
	address = frappe.db.get_value("Address", name, "*", as_dict=True) if name else None
	if not address:
		return {"given_name": holder[0], "family_name": holder[1], "organization_name": company}
	typed = recipients.read_name(address.address_title, party.name if party else "")
	if company:
		typed = typed.removeprefix(company).removeprefix(", ")
	given_name, family_name = split_name(typed, holder) if typed else holder
	said = {
		"given_name": given_name,
		"family_name": family_name,
		"organization_name": company,
		"street": get_street_line(address),
		"postcode": address.pincode,
		"city": address.city,
		"country": address.country and frappe.get_cached_value("Country", address.country, "code"),
	}
	return said | ({"phone_number": address.phone} if address.phone else {})


def split_name(name: str, holder: tuple[str, str]) -> tuple[str, str]:
	"""An address keeps one name: where it ends and the family's begins is known only of the account's own."""
	if recipients.is_same(name, " ".join(holder)):
		return holder
	first, _space, last = cstr(name).strip().partition(" ")
	return first, last


def is_made_for(paper, party) -> bool:
	"""A customer older than a guest's cart was made by whoever used the same e-mail address before: that name is nobody's to
	read here."""
	return bool(party) and get_datetime(party.creation) > add_to_date(
		get_datetime(paper.creation), minutes=-1
	)


def get_guest_name(paper, party) -> str:
	"""Who comes for the order, else the name this guest gave."""
	if not paper.get("custom_guest_cart_key"):
		return ""
	if collector := paper.get(recipients.COLLECTOR_FIELDS[0]):
		return collector
	if not is_made_for(paper, party) or party.customer_type in recipients.COMPANIES:
		return ""
	return party.customer_name


def get_return_addresses() -> dict:
	"""Of a transaction no payment has taken up: Wallee refuses whoever sends its form, and gives the buyer back."""
	return {"success_url": get_url(CHECKOUT_PATH), "failed_url": get_url(CHECKOUT_PATH)}
