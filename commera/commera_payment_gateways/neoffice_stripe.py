# //// Neoffice — added file (no upstream equivalent). One pair of Stripe keys for Neoffice and its shop.
"""The shop is paid on the Stripe account connected in Neoffice: its keys are read there at each payment, never copied.

Upstream's settings hold a pair of their own, which the takeover of the former shop filled once. A merchant who connected
Stripe later did not find the card in his shop, and one who replaced his test keys by the real ones left the shop on the
test keys. That pair is used only where Neoffice knows no Stripe account.
"""

import json

import frappe
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from bwh_payments_core.currency import from_minor_units
from bwh_payments_core.models import RefundResult
from frappe.utils.data import add_to_date, cstr

from commera.commera_payment_gateways.stripe_embedded import EmbeddedStripeClient
from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE, has_payments
from commera.webshop_catalog.payment_methods import OLD_STRIPE, is_bare, read_pair

KEY_FIELDS = ("public_key", "private_key")
NO_KEYS = ("", "")
SETUP_PAGE = "stripe-setup-wizard"  # Neoffice's page of Stripe (payments app)


def find_account() -> dict | None:
	"""The Stripe account of Neoffice's own page (its « settings », whether it is « on », whether Stripe « tells » of payments).
	None where its keys were left at their first letters: nobody ever connected it."""
	if not has_payments():
		return None
	try:
		from payments.api.stripe_setup import shop_account
	except ImportError:  # upstream's payments app, or ours before it had that page
		return None

	account = shop_account()
	if account and is_bare(
		cstr(frappe.db.get_value(OLD_STRIPE, account["settings"], "publishable_key")).strip()
	):
		return None
	return account


def find_connected_keys() -> tuple[str, str] | None:
	"""The pair of that account, once it may take a payment."""
	account = find_account()
	return read_pair(account["settings"]) if account and account["on"] else None


def get_keys(settings) -> tuple[str, str]:
	"""The pair Stripe is asked with, for a payment already made too: an account switched off in Neoffice still answers for those.

	The pair kept here serves only where Neoffice knows no account: beside one, the money would go where nobody looks."""
	if account := find_account():
		return read_pair(account["settings"]) or NO_KEYS
	return (
		cstr(settings.public_key).strip(),
		cstr(settings.get_password("private_key", raise_exception=False)).strip(),
	)


def has_keys(settings) -> bool:
	"""Whether the shop may take a payment."""
	account = find_account()
	return not (account and not account["on"]) and not any(map(is_bare, get_keys(settings)))


def read_missing(settings, missing: list[str]) -> list[str]:
	"""What the merchant still has to type: no key once Stripe is connected in Neoffice. Its first letters are not a key."""
	others = [field for field in missing if field not in KEY_FIELDS]
	return others if has_keys(settings) else [*KEY_FIELDS, *others]


def describe_connection(settings) -> dict:
	"""For the merchant's card: the keys have one place, Neoffice's page of Stripe, so the card holds none of their fields.

	Left as upstream draws it where that page is missing, or where only the shop has keys."""
	is_connected = bool(find_connected_keys())
	if not frappe.db.exists("Page", SETUP_PAGE) or (not is_connected and has_keys(settings)):
		return {}
	return {
		"connection": {"is_connected": is_connected, "url": f"/app/{SETUP_PAGE}"},
		"groups": [],
		"webhook_url": None,
	}


def is_test_mode(settings) -> bool:
	return get_keys(settings)[0].startswith("pk_test_")


def is_over_with_the_trial(settings, session_id: str) -> bool:
	"""A trial payment left open when the shop went on the real keys: Stripe no longer finds it, no money ever comes of it,
	and its cart could neither be changed nor paid."""
	return session_id.startswith("cs_test_") and get_keys(settings)[0].startswith("pk_live_")


def get_shop_screen() -> dict | None:
	"""Where the shop's own switch for Stripe is, and how it stands: asked by Neoffice's page of Stripe (payments app).
	None while the former shop still sells: its ways to pay are set in the ERP."""
	from commera.webshop_catalog.takeover import is_serving

	if is_serving():
		return None
	is_on = bool(frappe.db.get_value("Payment Gateway Profile", "Stripe", "enabled"))
	return {"on": is_on, "url": "/commera/settings/payments?method=stripe"}


def on_stripe_event(log, method=None):
	"""Stripe tells Neoffice of each payment of the account, at an address its page sets up by itself: the shop's are read at
	once, for the buyer who closed the page as he paid. The hourly job finds what this misses.

	Nothing here may stop the event from being kept: the tills are paid by it too."""
	if log.event_type != "payment_intent.succeeded" or not log.signature_valid:
		return
	try:
		frappe.enqueue(
			"commera.commera_payment_gateways.neoffice_stripe.read_open_payments",
			queue="short",
			enqueue_after_commit=True,
			now=frappe.in_test,
			log_name=log.name,
		)
	except Exception:
		frappe.log_error("Shop: a payment told by Stripe waits for the hourly job")


def read_open_payments(log_name: str):
	"""Only the amount of the event is used: each open payment of that amount is read at Stripe itself."""
	from commera.core import system_user_session
	from commera.jobs import sweep_payment_request

	payload = json.loads(frappe.db.get_value("Webhook Event Log", log_name, "raw_payload"))
	paid = payload["data"]["object"]
	currency = paid["currency"].upper()
	open_payments = {
		"gateway": "Stripe",
		"status": "Pending",
		"currency_code": currency,
		"amount": from_minor_units(paid["amount"], currency),
		"creation": [">", add_to_date(None, days=-1)],
	}
	with system_user_session():
		for request in frappe.get_all(REQUEST_DOCTYPE, open_payments, pluck="name"):
			sweep_payment_request(request, "sync_status")


class PaidInNeoffice:
	"""What the shop's settings of Stripe do otherwise than upstream's: the class they inherit from comes first there."""

	def before_validate(self):
		"""Upstream asks for keys of the shop's own; ours are typed once, in Neoffice."""
		if find_account():
			self.flags.ignore_mandatory = True
			self.public_key = self.private_key = None

	def get_client(self):
		return EmbeddedStripeClient(
			super().get_client() if frappe.in_test else LiveStripeClient(get_keys(self)[1])
		)

	def get_payment_status(self, session_id: str) -> str:
		return (
			"Expired" if is_over_with_the_trial(self, session_id) else super().get_payment_status(session_id)
		)

	def get_embedded_form(self, session_id: str) -> dict | None:
		"""The card is typed on the checkout page (stripe_embedded.py)."""
		secret = self.get_client().get_client_secret(session_id)
		return secret and {
			"provider": "stripe",
			"publishable_key": get_keys(self)[0],
			"client_secret": secret,
		}

	def list_refunds(self, session_id: str) -> list[RefundResult] | None:
		"""Upstream's connector cannot list them: a refund whose answer was lost is found again here."""
		client = self.get_client()
		session = client.retrieve_checkout_session(session_id)
		refunds = client.list_refunds(session.payment_intent) if session.payment_intent else []
		if refunds is None:
			return None
		return [
			RefundResult(
				refund_id=refund.id,
				status=refund.status,
				amount=from_minor_units(refund.amount, session.currency),
			)
			for refund in refunds
		]
