# //// Neoffice — added file (no upstream equivalent). The payments app's gateways (Payrexx, Wallee, TWINT) behind
# //// Commera's checkout: the accounts, webhooks, refunds and bookkeeping the ERP already has.
"""One Payment Intent per Gateway Payment Request. `payments` is imported lazily: a site may lack it."""

import re
from urllib.parse import quote

import frappe
from bwh_payments_core.connectors import GatewayUnavailableError
from bwh_payments_core.contract import PaymentGatewayBase
from bwh_payments_core.currency import to_minor_units
from bwh_payments_core.models import CheckoutSession, RefundResult, WebhookEvent
from frappe import _
from frappe.utils import get_url
from frappe.utils.data import flt

from commera.checkout.refusals import get_opening_page
from commera.commera_payment_gateways.lost_refunds import REFUND, UNANSWERED
from commera.commera_payment_gateways.paypal.gateway import is_paypal_line_on
from commera.commera_swiss_payments import wallee_fields
from commera.commera_swiss_payments.twint_account import find_merchant, get_paid_company, paid_to
from commera.commera_swiss_payments.wallee_fields import CHECKOUT_PATH, REQUEST_DOCTYPE
from commera.shop_name import get_shop_details

CONFIRMATION_PATH = "/account/orders/confirmation"
TWINT_PAGE_PATH = "/twint-pay"
# A status the provider can still change. `failed` stays readable: a declined attempt can be followed by a paid one.
CLOSED_INTENT_STATUSES = ("succeeded", "canceled", "refunded")
READ_INTENT_STATUSES = ("processing", "succeeded", "failed", "canceled")
# Money given back before the shop heard of it places no order.
REQUEST_STATUS = {"succeeded": "Paid", "refunded": "Cancelled", "failed": "Not Paid", "canceled": "Cancelled"}


# What a buyer pays on Payrexx's page itself. Any other (PayPal, a bank's own page) refuses to open in a frame.
PAID_ON_THE_PAGE = frozenset(
	(
		"visa",
		"mastercard",
		"maestro",
		"american-express",
		"diners-club",
		"discover",
		"jcb",
		"apple-pay",
		"google-pay",
		"samsung-pay",
		"twint",
		"bank-transfer",
	)
)

# How Payrexx's and Wallee's drivers word an answer they did get: too slow, asked twice or too often is not a no.
PROVIDER_SAID_NO = re.compile(r"\bHTTP (?:200|4(?!08|09|29)\d\d)\b|\bstate=FAILED\b")


def has_payments() -> bool:
	return "payments" in frappe.get_installed_apps()


def confirmation_url(reference_id: str) -> str:
	if page := get_opening_page(reference_id):
		return get_url(page)
	return get_url(f"{CONFIRMATION_PATH}?reference_id={quote(reference_id)}")


def was_sent_back_by_the_provider(intent_name: str) -> bool:
	"""The intent reads refunded and no refund of the shop's made it so: the one being recorded now is the first."""
	if frappe.db.get_value("Payment Intent", intent_name, "status") != "refunded":
		return False
	request = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": intent_name}, "name")
	refunds = {"payment_request": request, "status": ["!=", "Failed"]}
	return bool(request) and frappe.db.count("Gateway Refund", refunds) <= 1


class IntentGateway(PaymentGatewayBase):
	# The provider calls the payments app's webhooks: the dashboard shows no Commera webhook address.
	commera_webhook = False
	channel: str
	driver_modules: str

	def find_missing(self) -> str | None:
		"""What stands in the way of a payment, as the merchant reads it on the card and when he turns it on."""
		if not has_payments():
			return _("{0} needs the Payments app on this site.").format(self.label)
		if not self.find_provider():
			return _("No {0} account is set up yet: set it up in the Payments app first.").format(self.label)
		return None

	def validate_ready(self):
		if missing := self.find_missing():
			frappe.throw(missing)

	def find_provider(self) -> str | None:
		from payments.drivers.registry import pick_provider

		return pick_provider(self.driver_modules, self.channel)

	def has_account(self) -> bool:
		"""Whether a payment can be taken: what the merchant is told to enter when it cannot."""
		return not self.find_missing()

	def create_session(
		self,
		amount: float,
		currency: str,
		reference: str | None = None,
		customer: dict | None = None,
		return_url: str | None = None,
	) -> CheckoutSession:
		from payments.api.intent import create_intent

		if missing := self.find_missing():
			self.refuse_to_start(missing)
		intent = create_intent(
			provider=self.find_provider(),
			channel=self.channel,
			amount=to_minor_units(amount, currency),
			currency=currency,
			metadata=self.get_intent_metadata(reference, customer or {})
			| self.get_return_metadata(return_url),
		)
		# The request is not in the database yet when it asks for its session: the link is written afterwards.
		frappe.db.set_value(
			"Payment Intent",
			intent["intent_name"],
			{"reference_doctype": REQUEST_DOCTYPE, "reference_name": reference},
			update_modified=False,
		)
		url = self.get_payment_url(intent, reference)
		if intent["status"] == "failed" or not url:
			self.refuse_to_start(f"{intent['intent_name']}: {intent['error_code']} {intent['error_message']}")
		return CheckoutSession(session_id=intent["intent_name"], redirect_url=url)

	def refuse_to_start(self, reason: str):
		frappe.log_error(
			title="Payment could not be started",
			message=f"{self.label} {reason}",
			defer_insert=True,  # the refusal below rolls this request back
		)
		frappe.throw(_("The payment could not be started. Please try again or choose another method."))

	def get_intent_metadata(self, reference: str | None, customer: dict) -> dict:
		shop = get_shop_details().name
		return {
			"description": frappe.flags.commera_payment_label or _("Order at {0}").format(shop),
			"language": (frappe.local.lang or "en")[:2],
		}

	def get_return_metadata(self, return_url: str | None) -> dict:
		"""Where the provider sends a buyer whose payment was not opened on the checkout."""
		return {}

	def get_payment_url(self, intent: dict, reference: str) -> str | None:
		return (intent["next_action_payload"] or {}).get("url")

	def get_payment_status(self, session_id: str) -> str:
		intent = frappe.get_doc("Payment Intent", session_id)
		if intent.status not in CLOSED_INTENT_STATUSES and intent.provider_intent_id:
			self.read_provider(intent)
		return REQUEST_STATUS.get(intent.status, "Pending")

	def read_provider(self, intent):
		# A provider that cannot be read says nothing about the money: the status stays as it was, and the
		# checkout goes on.
		try:
			status = self.ask_provider(intent)
		except Exception:
			frappe.log_error(title="The payment could not be read at the provider", defer_insert=True)
			return
		if status in READ_INTENT_STATUSES:
			intent.transition_to(status, event_source="poll", ignore_invalid=True)
			intent.reload()

	def ask_provider(self, intent) -> str | None:
		"""What the provider says of this payment (Payrexx: its driver reads it), None if it does not say."""
		from payments.drivers import registry

		driver = registry.resolve_driver(intent.provider, intent.channel)
		answer = driver.get_status(intent.provider_intent_id)
		return None if answer.error_code else answer.status

	def cancel_session(self, session_id: str) -> bool:
		from payments.api.intent import cancel_intent

		return cancel_intent(session_id, reason="cart_released")["status"] == "canceled"

	def refund_payment(self, session_id: str, amount: float, currency: str | None = None) -> RefundResult:
		from payments.api.intent import refund_intent

		# The provider already sent it back on its own side: it is booked, never asked a second time.
		if was_sent_back_by_the_provider(session_id):
			frappe.msgprint(
				_(
					"The provider had already sent money back itself: nothing was asked. Check the amount there."
				)
			)
			return RefundResult(refund_id=session_id, status="succeeded", amount=flt(amount))

		currency = currency or frappe.db.get_value("Payment Intent", session_id, "currency")
		try:
			refunded = refund_intent(session_id, to_minor_units(amount, currency))
		except frappe.ValidationError as error:
			# The payments app words « no », « not yet » and « no answer » alike once it has asked: only a clear no is one.
			asked = frappe.db.get_value("Payment Intent", session_id, "status") == "succeeded"
			if not asked or PROVIDER_SAID_NO.search(str(error)):
				raise
			frappe.clear_last_message()
			raise GatewayUnavailableError(str(error)) from error
		status = "succeeded" if refunded["status"] == "refunded" else refunded["status"]
		return RefundResult(refund_id=session_id, status=status, amount=flt(amount))

	def look_up_refunds(self, session_id: str) -> list[RefundResult] | None:
		"""A payment goes back once. The intent knows it once the provider's webhook said so; else the provider is asked what
		became of the refund. None: it cannot say, and a refund still on its way waits like one it does not show."""
		sent = [RefundResult(refund_id=session_id, status="succeeded")]
		intent = frappe.db.get_value("Payment Intent", session_id, ["status", "currency"], as_dict=True)
		if not intent or intent.status == "refunded":
			return sent if intent else None
		request = frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": session_id}, "name")
		amounts = frappe.get_all(REFUND, {"payment_request": request, **UNANSWERED}, pluck="amount")
		if len(amounts) != 1:
			return None
		from payments.api.intent import read_refund

		said = read_refund(session_id, to_minor_units(amounts[0], intent.currency))
		return {"refunded": sent, "none": []}.get(said)

	def handle_webhook(self, payload: bytes, headers: dict) -> WebhookEvent | None:
		# The providers call the payments app's webhooks; the intent's change reaches Commera from there (bridge.py).
		return None

	def get_transaction_ref(self, session_id: str) -> str | None:
		return frappe.db.get_value("Payment Intent", session_id, "provider_intent_id")


class PayrexxGateway(IntentGateway):
	label = "Payrexx"
	description = "Cards, TWINT and other methods through your Payrexx account."
	docs_url = "/app/payrexx-setup-wizard"
	channel = "payrexx_web"
	driver_modules = "payments.drivers.payrexx.%"

	def get_intent_metadata(self, reference: str | None, customer: dict) -> dict:
		metadata = super().get_intent_metadata(reference, customer)
		name = customer.get("name") or {}
		fields = {
			"forename": name.get("forenames"),
			"surname": name.get("surname"),
			"email": customer.get("email"),
			"phone": customer.get("phone"),
		}
		# The hosted page refuses to submit without an email: what the shopper gave is filled in.
		metadata["fields"] = {key: {"value": value} for key, value in fields.items() if value}
		metadata["purpose"] = metadata["description"]
		# //// Neoffice — PayPal has a line of its own (its fee, its shops): Payrexx's page leaves it out.
		if is_paypal_line_on() and (methods := self.methods_without_paypal()):
			metadata["payment_methods"] = methods
		return metadata

	def get_embedded_form(self, session_id: str) -> dict | None:
		"""Payrexx's own page, in a frame of the checkout: it refuses none (read on 31.12.2026). None for the whole window.
		`returns_to`: where a buyer who paid goes, and the address of the shop the driver sends him back to."""
		methods = set(self.read_methods())
		if is_paypal_line_on():
			methods.discard("paypal")
		if not methods or methods - PAID_ON_THE_PAGE:
			return None
		return {"provider": "payrexx", "mode": "page", "returns_to": confirmation_url(session_id)}

	def cancel_session(self, session_id: str) -> bool:
		# Authorised and not settled yet: deleted there now, it could be taken together with the next one. A bank can let an
		# authorisation go, and the payments app keeps « processing » then: Payrexx itself says that it waits for a payment again.
		intent = frappe.get_doc("Payment Intent", session_id)
		if intent.status == "processing":
			try:
				is_open_again = self.ask_provider(intent) == "requires_action"
			except Exception:
				frappe.log_error(title="The payment could not be read at the provider", defer_insert=True)
				return False
			if not is_open_again:
				return False
		return super().cancel_session(session_id)

	def methods_without_paypal(self) -> list[str] | None:
		"""The account's own list less PayPal, or None when PayPal is not on it."""
		methods = self.account_methods()
		if "paypal" not in methods:
			return None
		return [method for method in methods if method != "paypal"] or None

	def takes_cards(self) -> bool:
		"""Many accounts are for TWINT alone. One whose list cannot be read is taken as selling cards."""
		methods = self.read_methods()
		return not methods or bool({"visa", "mastercard"}.intersection(methods))

	def read_methods(self) -> list[str]:
		return self.account_methods() if has_payments() else []

	def account_methods(self) -> list[str]:
		"""What the site's Payrexx page offers: the channel's own choice, else what the account answered."""
		from payments.setup.provider_setup import read_state

		config = frappe.db.get_value(
			"Provider Channel Settings",
			{"provider": self.find_provider(), "channel": self.channel},
			"config_json",
		)
		chosen = (frappe.parse_json(config or "{}") or {}).get("payment_methods")
		return chosen or (read_state("payrexx_setup_status").get("connection") or {}).get("methods") or []


class WalleeGateway(IntentGateway):
	label = "Wallee"
	description = "Cards, TWINT and other methods through your Wallee account."
	docs_url = "/app/wallee-setup-wizard"
	channel = "wallee_web"
	closes_no_payment = (
		True  # Wallee gives up a payment itself, 37 minutes later: checkout/neo_payments.py, take_up
	)
	driver_modules = "payments.drivers.wallee.%"

	def get_intent_metadata(self, reference: str | None, customer: dict) -> dict:
		metadata = super().get_intent_metadata(reference, customer)
		request = frappe.flags.commera_opening_request
		if request:
			metadata |= wallee_fields.describe_buyer(request, customer)
		if not reference:
			return metadata | wallee_fields.get_return_addresses()
		if request and frappe.flags.commera_draws_payment_form and self.draws_in_the_page():
			metadata["transaction_id"] = wallee_fields.read_kept(self.find_provider(), request)
		# Wallee sends the buyer where the transaction says; Commera's confirmation reads the request by name.
		metadata["success_url"] = confirmation_url(reference)
		metadata["failed_url"] = get_url(CHECKOUT_PATH)
		return metadata

	def get_return_metadata(self, return_url: str | None) -> dict:
		return {"success_url": return_url, "failed_url": return_url} if return_url else {}

	def draws_in_the_page(self) -> bool:
		return has_payments() and read_payment_mode(self.find_provider()) == "iFrame"

	def get_checkout_fields(self) -> dict | None:
		"""For a page that draws Wallee's fields in the method's own line, as it draws Stripe's."""
		return {"provider": "wallee"} if self.draws_in_the_page() else None

	def open_checkout_fields(self, request) -> dict | None:
		return wallee_fields.open_fields(self, request) if self.draws_in_the_page() else None

	def get_embedded_form(self, session_id: str) -> dict | None:
		"""Wallee's lightbox or iFrame, as `Wallee Settings` says; None to go to Wallee's own page."""
		intent = frappe.db.get_value(
			"Payment Intent", session_id, ["provider", "provider_intent_id"], as_dict=True
		)
		mode = read_payment_mode(intent.provider)
		if mode not in ("Lightbox", "iFrame"):
			return None
		try:
			return wallee_fields.read_form(mode, intent.provider_intent_id, intent.provider)
		except Exception:
			# The payment page Wallee gave with the transaction still takes the money.
			frappe.log_error(title="Wallee's payment form could not be read", defer_insert=True)
			return None

	def ask_provider(self, intent) -> str | None:
		"""Wallee's web driver has no status call: the transaction is read as the payments app's poll reads it."""
		from payments.drivers import registry
		from payments.drivers.wallee.terminal_driver import _TX_STATE_TO_STATUS, _state_value

		driver = registry.resolve_driver(intent.provider, intent.channel)
		transaction = driver._services()[0].get_payment_transactions_id(
			int(intent.provider_intent_id), driver._wallee_provider.space_id
		)
		return _TX_STATE_TO_STATUS.get(_state_value(transaction.state) or "")


def read_payment_mode(provider: str | None) -> str | None:
	"""One `Wallee Settings` per account, named by its provider: the one the payment is, or will be, opened on."""
	return frappe.db.get_value("Wallee Settings", provider, "payment_mode") if provider else None


class TwintGateway(IntentGateway):
	label = "TWINT"
	description = "TWINT directly, with a QR code. Swiss francs only."
	docs_url = "/app/twint-bridge-settings"
	channel = "twint_web"
	driver_modules = "payments.drivers.twint.%"

	def supported_currencies(self) -> tuple[str, ...]:
		return ("CHF",)

	def find_missing(self) -> str | None:
		if missing := super().find_missing():
			return missing
		if find_merchant(self):
			return None
		return _(
			"The shop has no TWINT account that is surely its own. In the Payments app, keep one provider on and link the shop's account to it, with its company."
		)

	def pays_company(self, company: str) -> bool:
		"""TWINT has an account for each company. The other gateways have one contract, the shop's."""
		with paid_to(company):
			return self.has_account()

	def get_intent_metadata(self, reference: str | None, customer: dict) -> dict:
		# Kept on the payment: it is read, captured and given back on the account it was opened on. The payments app
		# refuses an account of another company than the one said.
		return super().get_intent_metadata(reference, customer) | {
			"company": get_paid_company(),
			"twint_merchant_uuid": find_merchant(self),
		}

	def get_embedded_form(self, order_ref: str) -> dict:
		"""What the checkout's TWINT dialog shows, for the page that draws it."""
		from payments.integrations.twint.api import get_ios_schemes

		from commera.commera_swiss_payments.twint_page import get_page_data
		from commera.sdk.format import money

		payment = get_page_data(frappe.db.get_value(REQUEST_DOCTYPE, {"order_ref": order_ref}, "name"))
		return {
			"provider": "twint",
			"intent": payment["intent_name"],
			"access_token": payment["access_token"],
			"pairing_token": payment["pairing_token"],
			"qr_svg": payment["qr_svg"],
			"amount_label": money(payment["amount"], payment["currency"]),
			"confirmation_url": payment["confirmation_url"],
			# The payments list is all brand names but its last entry.
			"apps": [
				{**app, "display_name": f"{_('Other')} TWINT"}
				if app["display_name"] == "Other TWINT"
				else app
				for app in get_ios_schemes()["schemes"]
			],
		}

	def get_payment_url(self, intent: dict, reference: str) -> str | None:
		# TWINT has no hosted page: our page shows the QR code of the intent and waits for the payment.
		if intent["status"] == "failed":
			return None
		return get_url(f"{TWINT_PAGE_PATH}?reference_id={quote(reference)}")

	def ask_provider(self, intent) -> str | None:
		"""TWINT's driver has no status call either, and a confirmed payment must be captured: the payments
		app's own pass over one payment does both, and moves the intent itself."""
		from payments.api.twint import _process_one_intent

		fields = ("name", "provider", "channel", "amount", "provider_intent_id", "metadata_json", "creation")
		row = {field: intent.get(field) for field in (*fields, "created_at", "status")}
		_process_one_intent(row, {"checked": 0, "advanced": 0, "errors": 0, "skipped": 0})
		intent.reload()
		return None
