# //// Neoffice — added file (no upstream equivalent). PayPal on the same contract as the other gateways.
"""The buyer approves on PayPal's page; the money is taken by our own status sync, and only while the request
is open. An approval left behind takes nothing."""

import json
from uuid import uuid4

import frappe
import phonenumbers
from bwh_payments_core.connectors import GatewayUnavailableError
from bwh_payments_core.contract import PaymentGatewayBase
from bwh_payments_core.currency import validate_transaction_currency
from bwh_payments_core.models import CheckoutSession, PaymentResult, RefundResult, WebhookEvent
from frappe import _
from frappe.utils.data import cstr, flt

from commera.commera_payment_gateways.connectors import get_connector_doctypes
from commera.commera_payment_gateways.paypal.client import BasePayPalClient, LivePayPalClient, PayPalRefused
from commera.commera_payment_gateways.paypal.stub import StubPayPalClient

SETTINGS_DOCTYPE = "PayPal Gateway Settings"
REQUEST_DOCTYPE = "Gateway Payment Request"
# PayPal's own button and window (JavaScript SDK v6), drawn by the checkout.
SDK_SCRIPTS = {
	"Live": "https://www.paypal.com/web-sdk/v6/core",
	"Test": "https://www.sandbox.paypal.com/web-sdk/v6/core",
}
# A locale the SDK does not know stops it, the browser's own included: these it takes (tried on 22.12.2026).
SDK_LOCALES = {"de": "de-CH", "en": "en-CH", "fr": "fr-CH", "it": "it-IT"}
# The other lines that may take a card: with one of them on, a second "card" button would only puzzle the buyer.
CARD_CONNECTORS = (
	"Payrexx Gateway Settings",
	"Razorpay Gateway Settings",
	"Stripe Gateway Settings",
	"Telr Gateway Settings",
	"Wallee Gateway Settings",
)
# PayPal's list, and the three it takes in whole amounts only.
CURRENCIES = (
	"AUD BRL CAD CHF CNY CZK DKK EUR GBP HKD HUF ILS JPY MXN MYR NOK NZD PHP PLN SEK SGD THB TWD USD"
).split()
WHOLE_CURRENCIES = ("HUF", "JPY", "TWD")
# Refusals of a capture that end the payment: the buyer's means of paying, or PayPal's own answer.
DECLINED_ISSUES = (
	"INSTRUMENT_DECLINED",
	"PAYER_ACCOUNT_LOCKED_OR_CLOSED",
	"PAYER_ACCOUNT_RESTRICTED",
	"PAYER_CANNOT_PAY",
	"PAYMENT_DENIED",
	"TRANSACTION_REFUSED",
)
CAPTURED = ("COMPLETED", "PARTIALLY_REFUNDED", "REFUNDED")
REFUND_STATUSES = {
	"COMPLETED": "succeeded",
	"PENDING": "pending",
	"FAILED": "failed",
	"CANCELLED": "cancelled",
}
# The five headers PayPal signs a webhook with, in the names its check asks for.
PROOF_FIELDS = ("auth_algo", "cert_url", "transmission_id", "transmission_sig", "transmission_time")
CAPTURE_EVENTS = ("PAYMENT.CAPTURE.COMPLETED", "PAYMENT.CAPTURE.DECLINED", "PAYMENT.CAPTURE.DENIED")
REFUND_EVENTS = ("PAYMENT.CAPTURE.REFUNDED", "PAYMENT.REFUND.PENDING", "PAYMENT.REFUND.FAILED")
# What read_event understands: the webhook asks for these and nothing else.
WEBHOOK_EVENTS = ("CHECKOUT.ORDER.APPROVED", *CAPTURE_EVENTS, *REFUND_EVENTS)
WEBHOOK_EXISTS_ISSUE = "WEBHOOK_URL_ALREADY_EXISTS"


class PayPalGateway(PaymentGatewayBase):
	label = "PayPal"
	credential_fields = ("client_id", "client_secret", "success_url", "failure_url")
	description = "PayPal account or card, through your PayPal business account."
	docs_url = "https://developer.paypal.com/dashboard/applications"
	# Once a request is closed nothing more is captured, so a late event may safely ask PayPal again.
	verify_late_payment = True
	pending_timeout_seconds = 6 * 60 * 60

	def get_gateway_name(self) -> str:
		return "PayPal"

	def get_client(self) -> BasePayPalClient:
		secret = self.get_password("client_secret", raise_exception=False)
		if frappe.in_test:
			return StubPayPalClient(self.client_id, secret, self.mode)
		return LivePayPalClient(self.client_id, secret, self.mode)

	def supported_currencies(self) -> tuple[str, ...]:
		return tuple(CURRENCIES)

	def test_connection(self) -> dict:
		if not self.client_id or not self.get_password("client_secret", raise_exception=False):
			frappe.throw(_("Set the Client ID and the Secret of your PayPal app first."))
		try:
			self.get_client().check_credentials()
		except PayPalRefused:
			frappe.throw(_("PayPal refuses these keys in {0} mode.").format(_(self.mode or "Test")))
		return {"environment": self.mode or "Test"}

	def register_webhook(self, url: str) -> str | None:
		"""Have PayPal call this address: the merchant has no webhook to add by hand.

		The buyer's return and our hourly sync take the money without it, so a refusal is told and the line stays on.
		"""
		client = self.get_client()
		try:
			webhook = find_webhook(client, url) or add_webhook(client, url)
			# Kept before its events are looked at: a webhook that lacks some already reports the others.
			if webhook["id"] != self.webhook_id:
				self.db_set("webhook_id", webhook["id"])
			add_missing_events(client, webhook)
		except (PayPalRefused, GatewayUnavailableError) as error:
			return _(
				"The shop could not ask PayPal to report payments. {0}. Payments still come in; save again to try once more."
			).format(str(error).rstrip("."))
		return None

	def forget_webhook_of_other_keys(self):
		"""A webhook belongs to one PayPal app: under other keys, or in the other mode, its id proves nothing."""
		changed = self.has_value_changed("client_id") or self.has_value_changed("mode")
		if changed and not self.has_value_changed("webhook_id"):
			self.webhook_id = None

	def get_checkout_button(self) -> dict:
		"""For a page that draws PayPal's button. The Client ID is public by design; the secret stays here."""
		return {
			"provider": "paypal",
			"client_id": self.client_id,
			"script_url": SDK_SCRIPTS["Live" if self.mode == "Live" else "Test"],
			"locale": get_locale(),
			# A buyer without a PayPal account pays by card in the page, if PayPal allows it for this shop.
			"card": not is_card_sold_elsewhere(),
		}

	def get_embedded_form(self, order_ref: str) -> dict:
		"""The order PayPal's window shows, and where the buyer goes once it is approved: the page they would
		come back to from PayPal's own, which asks for the money."""
		from commera.checkout_state import get_confirmation_url, get_opening_page

		reference = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": order_ref}, "name")
		return {
			"provider": "paypal",
			"order_id": order_ref,
			"confirmation_url": get_opening_page(reference) or get_confirmation_url(reference),
		}

	def create_session(
		self,
		amount: float,
		currency: str,
		reference: str | None = None,
		customer: dict | None = None,
		return_url: str | None = None,
	) -> CheckoutSession:
		validate_transaction_currency(currency)
		success_url = return_url or self.build_success_url(reference)
		cancel_url = return_url or self.failure_url
		# PayPal's button is for its accounts, so its window opens on the login. A buyer sent to PayPal's page has no
		# card button beside it: that page then shows the card form, with the login above. Never the sign-up.
		drawn = frappe.flags.commera_draws_payment_form
		context = {
			"user_action": "PAY_NOW",
			"landing_page": "LOGIN" if drawn or is_card_sold_elsewhere() else "GUEST_CHECKOUT",
			"locale": get_locale(),
			# The delivery address is already on the order: PayPal does not ask for one.
			"shipping_preference": "NO_SHIPPING",
			"return_url": success_url,
			"cancel_url": cancel_url,
		}
		shop = frappe.db.get_single_value(
			"Website Settings", "app_name"
		) or frappe.defaults.get_global_default("company")
		unit = {
			"reference_id": reference or "order",
			"custom_id": reference or "order",
			"description": (frappe.flags.commera_payment_label or _("Order at {0}").format(shop))[:127],
			"amount": {"currency_code": currency, "value": format_amount(amount, currency)},
		}
		order = open_order(self.get_client(), unit, context, read_buyer(customer or {}))
		return CheckoutSession(
			session_id=order["id"],
			redirect_url=read_link(order, "payer-action") or read_link(order, "approve"),
			success_url=success_url,
			cancel_url=cancel_url,
			failure_url=cancel_url,
		)

	def build_success_url(self, reference: str | None) -> str:
		if not self.success_url:
			frappe.throw(_("Please set a Success URL in PayPal Gateway Settings"))
		# The confirmation page finds the payment by our own name: PayPal's answer carries no id it reads.
		separator = "&" if "?" in self.success_url else "?"
		return f"{self.success_url}{separator}reference_id={reference}"

	def get_payment_status(self, session_id: str) -> str:
		return self.get_payment_result(session_id).status

	def get_payment_result(self, session_id: str) -> PaymentResult:
		client = self.get_client()
		try:
			order = client.get_order(session_id)
		except PayPalRefused as error:
			if error.status_code == 404:
				# Unknown to these keys: nothing is claimed either way, the request runs out of time.
				return PaymentResult(status="Pending", reason_code="unknown_order")
			raise
		if order.get("status") != "APPROVED" or not may_capture(session_id):
			return read_result(order)
		try:
			return read_result(client.capture_order(session_id, request_id=f"capture-{session_id}"))
		except PayPalRefused as error:
			order = client.get_order(session_id)
			if order.get("status") != "COMPLETED" and error.issue in DECLINED_ISSUES:
				return PaymentResult(status="Not Paid", reason_code=error.issue, gateway_message=str(error))
			return read_result(order)

	def get_transaction_ref(self, session_id: str) -> str | None:
		capture = first_capture(self.get_client().get_order(session_id))
		return capture["id"] if capture and capture.get("status") in CAPTURED else None

	def cancel_session(self, session_id: str) -> bool:
		"""An order is not voided at PayPal, and need not be: only our sync captures, and only an open request.
		So it is released unless money was taken or is on its way."""
		try:
			order = self.get_client().get_order(session_id)
		except (PayPalRefused, GatewayUnavailableError):
			frappe.clear_last_message()
			return False
		if not first_capture(order):
			return True
		return read_result(order).status == "Not Paid"

	def refund_payment(self, session_id: str, amount: float, currency: str | None = None) -> RefundResult:
		client = self.get_client()
		capture = first_capture(client.get_order(session_id))
		if not capture or capture.get("status") not in CAPTURED:
			frappe.throw(_("PayPal holds no captured payment for this order, so it cannot be refunded."))
		currency = currency or capture["amount"]["currency_code"]
		refund = client.refund_capture(
			capture["id"],
			{"amount": {"currency_code": currency, "value": format_amount(amount, currency)}},
			request_id=f"refund-{uuid4().hex}",
		)
		status = refund.get("status")
		if status in ("FAILED", "CANCELLED"):
			frappe.throw(_("Refund failed with status: {0}").format(status))
		returned = (refund.get("amount") or {}).get("value")
		return RefundResult(
			refund_id=refund.get("id"),
			status=REFUND_STATUSES.get(status, "pending"),
			amount=flt(returned) if returned else amount,
		)

	def get_refund_status(self, session_id: str, refund_id: str) -> RefundResult:
		return read_refund(self.get_client().get_refund(refund_id))

	def list_refunds(self, session_id: str) -> list[RefundResult]:
		order = self.get_client().get_order(session_id)
		return [
			read_refund(refund)
			for unit in order.get("purchase_units") or []
			for refund in (unit.get("payments") or {}).get("refunds") or []
		]

	def handle_webhook(self, payload: bytes, headers: dict) -> WebhookEvent | None:
		if not self.webhook_id:
			frappe.throw(_("Webhook ID is not configured in PayPal Gateway Settings"))
		sent = {key.lower(): value for key, value in headers.items()}
		proof = {field: sent.get(f"paypal-{field.replace('_', '-')}") for field in PROOF_FIELDS}
		if not all(proof.values()):
			frappe.throw(_("Missing PayPal signature headers"))
		if not self.get_client().verify_webhook(proof, self.webhook_id, payload):
			frappe.throw(_("PayPal did not confirm this webhook"))
		return read_event(json.loads(payload))


def find_webhook(client: BasePayPalClient, url: str) -> dict | None:
	return next((webhook for webhook in client.list_webhooks() if webhook.get("url") == url), None)


def add_webhook(client: BasePayPalClient, url: str) -> dict:
	try:
		return client.create_webhook(url, list(WEBHOOK_EVENTS))
	except PayPalRefused as error:
		# Two saves at once: the other one was first.
		webhook = find_webhook(client, url) if error.issue == WEBHOOK_EXISTS_ISSUE else None
		if not webhook:
			raise
		return webhook


def add_missing_events(client: BasePayPalClient, webhook: dict):
	events = {event.get("name") for event in webhook.get("event_types") or []}
	if "*" not in events and not events.issuperset(WEBHOOK_EVENTS):
		client.set_webhook_events(webhook["id"], sorted(events.union(WEBHOOK_EVENTS)))


def open_order(client: BasePayPalClient, unit: dict, context: dict, buyer: dict) -> dict:
	def ask(wallet: dict) -> dict:
		return client.create_order(
			{"intent": "CAPTURE", "purchase_units": [unit], "payment_source": {"paypal": wallet}},
			request_id=f"create-{uuid4().hex}",
		)

	try:
		return ask({"experience_context": context, **buyer})
	except PayPalRefused as error:
		if not buyer or error.status_code not in (400, 422):
			raise
		# A mail or a postcode PayPal cannot read must not cost the sale: it asks the buyer itself.
		return ask({"experience_context": context})


def read_buyer(customer: dict) -> dict:
	"""What the order knows of its buyer. With all of it PayPal's card form asks for the card alone.

	The canton is not sent: one PayPal does not place makes the form ask for the whole address again.
	"""
	name, address = customer.get("name") or {}, customer.get("address") or {}
	country = address.get("country") and frappe.get_cached_value("Country", address["country"], "code")
	buyer = {"email_address": customer.get("email")}
	if name.get("forenames") and name.get("surname"):
		buyer["name"] = {"given_name": name["forenames"], "surname": name["surname"]}
	if country:
		lines = {
			"address_line_1": address.get("line1"),
			"admin_area_2": address.get("city"),
			"postal_code": address.get("pincode"),
			"country_code": country.upper(),
		}
		buyer["address"] = {key: value for key, value in lines.items() if value}
	if number := read_phone(customer.get("phone"), country):
		buyer["phone"] = {"phone_number": {"national_number": number}}
	return {key: value for key, value in buyer.items() if value}


def read_phone(phone: str | None, country: str | None) -> str | None:
	"""Its digits with the country's in front, as PayPal takes them. None for what is no number."""
	try:
		number = phonenumbers.parse(phone or "", (country or "").upper() or None)
	except phonenumbers.NumberParseException:
		return None
	if not phonenumbers.is_valid_number(number):
		return None
	return phonenumbers.format_number(number, phonenumbers.PhoneNumberFormat.E164).lstrip("+")


def get_locale() -> str:
	return SDK_LOCALES.get(cstr(frappe.local.lang).split("-")[0], SDK_LOCALES["en"])


def is_card_sold_elsewhere() -> bool:
	"""Another line of the shop takes cards. One that knows its account (Payrexx) says so itself."""
	# A line left on whose connector is not registered is not offered (connectors.py), so it takes nothing.
	sold = [name for name in CARD_CONNECTORS if name in get_connector_doctypes()]
	lines = frappe.get_all(
		"Payment Gateway Profile",
		{"gateway_settings": ("in", sold), "enabled": 1},
		pluck="gateway_settings",
	)
	connectors = [frappe.get_cached_doc(line) for line in lines]
	return any(not hasattr(line, "takes_cards") or line.takes_cards() for line in connectors)


def is_paypal_line_on() -> bool:
	"""The shop sells PayPal on its own line, so no other provider's page offers it beside."""
	return bool(
		frappe.db.exists("Payment Gateway Profile", {"gateway_settings": SETTINGS_DOCTYPE, "enabled": 1})
	)


def may_capture(order_id: str) -> bool:
	"""Only an open request takes money. The row is locked, so releasing a cart and capturing never cross."""
	return (
		frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": order_id}, "status", for_update=True) == "Pending"
	)


def read_result(order: dict) -> PaymentResult:
	if capture := first_capture(order):
		state = capture.get("status")
		if state in CAPTURED:
			return PaymentResult(status="Paid", transaction_ref=capture.get("id"))
		reason = (capture.get("status_details") or {}).get("reason") or state
		if state in ("DECLINED", "FAILED"):
			return PaymentResult(status="Not Paid", reason_code=reason)
		return PaymentResult(status="Pending", reason_code=reason, transaction_ref=capture.get("id"))
	if order.get("status") == "VOIDED":
		return PaymentResult(status="Cancelled")
	return PaymentResult(status="Pending")


def read_refund(refund: dict) -> RefundResult:
	value = (refund.get("amount") or {}).get("value")
	return RefundResult(
		refund_id=refund.get("id"),
		status=REFUND_STATUSES.get(refund.get("status"), "pending"),
		amount=flt(value) if value else None,
	)


def read_event(event: dict) -> WebhookEvent | None:
	kind, resource, event_id = event.get("event_type"), event.get("resource") or {}, event.get("id")
	if kind == "CHECKOUT.ORDER.APPROVED":
		unit = (resource.get("purchase_units") or [{}])[0]
		# Not "Paid": nothing is taken yet. Our sync captures, if the request is still open.
		return WebhookEvent(
			session_id=resource.get("id"),
			status="Pending",
			sync_status=True,
			event_id=event_id,
			reference=unit.get("custom_id"),
		)
	if kind in CAPTURE_EVENTS:
		order_id = ((resource.get("supplementary_data") or {}).get("related_ids") or {}).get("order_id")
		if not order_id:
			return None
		paid = kind == "PAYMENT.CAPTURE.COMPLETED"
		return WebhookEvent(
			session_id=order_id,
			status="Paid" if paid else "Not Paid",
			sync_status=True,
			event_id=event_id,
			reference=resource.get("custom_id"),
			transaction_ref=resource.get("id") if paid else None,
		)
	if kind in REFUND_EVENTS:
		capture_link = read_link(resource, "up")
		value = (resource.get("amount") or {}).get("value")
		return WebhookEvent(
			refund_id=resource.get("id"),
			status=REFUND_STATUSES.get(resource.get("status"), "pending"),
			refund_amount=flt(value) if value else None,
			transaction_ref=capture_link.rstrip("/").rsplit("/", 1)[-1] if capture_link else None,
			event_id=event_id,
		)
	return None


def first_capture(order: dict) -> dict | None:
	for unit in order.get("purchase_units") or []:
		for capture in (unit.get("payments") or {}).get("captures") or []:
			return capture
	return None


def read_link(resource: dict, rel: str) -> str | None:
	return next((link.get("href") for link in resource.get("links") or [] if link.get("rel") == rel), None)


def format_amount(amount: float, currency: str) -> str:
	decimals = 0 if currency.upper() in WHOLE_CURRENCIES else 2
	if not decimals and abs(flt(amount) - flt(amount, 0)) > 0.000001:
		frappe.throw(_("PayPal charges {0} in whole amounts only.").format(currency))
	return f"{flt(amount, decimals):.{decimals}f}"
