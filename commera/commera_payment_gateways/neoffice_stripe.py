# //// Neoffice — added file (no upstream equivalent). One pair of Stripe keys for Neoffice and its shop.
"""The shop is paid on the Stripe account connected in Neoffice: its keys are read there at each payment, never copied.

Upstream's settings hold a pair of their own, which the takeover of the former shop filled once. A merchant who connected
Stripe later did not find the card in his shop, and one who replaced his test keys by the real ones left the shop on the
test keys. That pair is used only where Neoffice knows no Stripe account.
"""

import json

import frappe
import stripe
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from bwh_payments_core.currency import from_minor_units
from bwh_payments_core.models import RefundResult, WebhookEvent
from frappe.utils.data import add_to_date, cstr

from commera.commera_payment_gateways.stripe_embedded import CARD, EmbeddedStripeClient, is_card_payment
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

	Left as upstream draws it where that page is missing, or where only the shop has keys. The way to that page is for whoever
	may open it."""
	is_connected = bool(find_connected_keys())
	if not frappe.db.exists("Page", SETUP_PAGE) or (not is_connected and has_keys(settings)):
		return {}
	may_open = frappe.get_doc("Page", SETUP_PAGE).is_permitted()
	return {
		"connection": {"is_connected": is_connected, "url": f"/app/{SETUP_PAGE}" if may_open else None},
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
	return {"on": is_profile_on("Stripe"), "url": "/commera/settings/payments?method=stripe"}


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
	"""The payment the event names, typed in the page's fields. Else each one open on Stripe's own page for that amount, read at
	Stripe itself: the event does not say which."""
	from commera.checkout.jobs import sweep_payment_request
	from commera.platform.session import system_user_session

	payload = json.loads(frappe.db.get_value("Webhook Event Log", log_name, "raw_payload"))
	paid = payload["data"]["object"]
	currency = paid["currency"].upper()
	is_open = {"gateway": "Stripe", "status": "Pending"}
	of_that_amount = {
		"order_ref": ["like", "cs_%"],
		"currency_code": currency,
		"amount": from_minor_units(paid["amount"], currency),
		"creation": [">", add_to_date(None, days=-1)],
	}
	named = frappe.get_all(REQUEST_DOCTYPE, {**is_open, "order_ref": paid["id"]}, pluck="name")
	with system_user_session():
		for request in named or frappe.get_all(REQUEST_DOCTYPE, {**is_open, **of_that_amount}, pluck="name"):
			sweep_payment_request(request, "sync_status")


def find_twint():
	"""TWINT by Stripe (payments app) where the merchant's account takes it and the shop has no line of its own for it: one TWINT,
	never two. None where there is none, or where it cannot be found out: that never closes the page to a card."""
	account = find_account()
	if not (account and account["on"]) or is_profile_on("TWINT"):
		return None
	try:
		from payments.api.stripe_setup import provider_of
		from payments.drivers.stripe import twint

		return twint if twint.is_taken(provider_of(account["settings"]), None) else None
	except Exception:
		frappe.log_error("Shop: whether Stripe takes TWINT could not be read")
		return None


def describe_twint() -> dict | None:
	"""For the page: which amounts it takes."""
	twint = find_twint()
	return twint and {"currency": twint.CURRENCY, "least": twint.LEAST, "most": twint.MOST}


def is_profile_on(label: str) -> bool:
	return bool(frappe.db.get_value("Payment Gateway Profile", label, "enabled"))


def list_ways(amount: int, currency: str) -> list[str]:
	"""What the fields of the page take for this amount, in the smallest unit: the card, with the wallets that carry one, and TWINT.
	Never whatever the account has: a transfer or an instalment plan answers days later, and the order waits for the money."""
	twint = find_twint()
	return [*CARD, twint.METHOD] if twint and twint.fits(amount, currency) else CARD


def forget_twint(why: str):
	from payments.api.stripe_setup import provider_of
	from payments.drivers.stripe import twint

	twint.refused(provider_of(find_account()["settings"]), why)


def read_billing(order_ref: str) -> dict:
	"""What the buyer already typed on the checkout: Stripe's fields do not ask for it again."""
	fields = ["customer_forenames", "customer_surname", "customer_email", "customer_address", "company"]
	request = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": order_ref}, fields, as_dict=True)
	address = frappe._dict()
	if request.customer_address:
		address = frappe.db.get_value(
			"Address", request.customer_address, ["country", "pincode"], as_dict=True
		)
	country = address.country or frappe.get_cached_value("Company", request.company, "country")
	said = {
		"name": " ".join(filter(None, (request.customer_forenames, request.customer_surname))),
		"email": request.customer_email,
	}
	return {
		**{key: value for key, value in said.items() if value},  # Stripe refuses an empty one
		"address": {
			"country": cstr(frappe.get_cached_value("Country", country, "code")).upper(),
			"postal_code": cstr(address.pincode),
		},
	}


class PaidInNeoffice:
	"""What the shop's settings of Stripe do otherwise than upstream's: the class they inherit from comes first there."""

	def before_validate(self):
		"""Upstream asks for keys of the shop's own; ours are typed once, in Neoffice."""
		if find_account():
			self.flags.ignore_mandatory = True
			self.public_key = self.private_key = None

	def get_client(self):
		inner = super().get_client() if frappe.in_test else LiveStripeClient(get_keys(self)[1])
		return EmbeddedStripeClient(inner, list_ways, forget_twint)

	def get_payment_status(self, session_id: str) -> str:
		if is_over_with_the_trial(self, session_id):
			return "Expired"
		try:
			return super().get_payment_status(session_id)
		except stripe.InvalidRequestError as error:
			# A payment typed in the page does not say in its reference that it was a trial: Stripe does.
			if "exists in test mode" in str(error):
				return "Expired"
			raise

	def handle_webhook(self, payload: bytes, headers: dict) -> WebhookEvent | None:
		"""Upstream's connector knows the events of Stripe's own page. Once it has checked who signs, ours reads the payment typed
		in the shop's."""
		if event := super().handle_webhook(payload, headers):
			return event
		event = json.loads(payload)
		if event["type"] != "payment_intent.succeeded":
			return None
		return WebhookEvent(session_id=event["data"]["object"]["id"], status="Paid", event_id=event["id"])

	def get_checkout_fields(self) -> dict:
		"""For a page that draws Stripe's fields in the method's own line. The public key is public by design."""
		return {
			"provider": "stripe",
			"publishable_key": get_keys(self)[0],
			"locale": cstr(frappe.local.lang).split("-")[0],
			"twint": describe_twint(),
		}

	def get_embedded_form(self, order_ref: str) -> dict | None:
		"""The payment behind those fields, and where the buyer goes once it is made."""
		from commera.checkout.placement import get_confirmation_url
		from commera.checkout.refusals import get_opening_page

		if not is_card_payment(order_ref):
			return None
		payment = self.get_client().retrieve_card_payment(order_ref)
		reference = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": order_ref}, "name")
		return {
			"provider": "stripe",
			"client_secret": payment.client_secret,
			"amount": payment.amount,
			"ways": list(payment.payment_method_types),
			"twint": describe_twint(),  # the page may have read it before Stripe refused it, or gave it
			"billing_details": read_billing(order_ref),
			"confirmation_url": get_opening_page(reference) or get_confirmation_url(reference),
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
