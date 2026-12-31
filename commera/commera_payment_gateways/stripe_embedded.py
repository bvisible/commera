# //// Neoffice — added file (no upstream equivalent). The card is typed in the checkout page, in Stripe's own fields.
"""The card is typed on the shop's checkout, as the old shop did, instead of on Stripe's page.

The connector asks for a Checkout Session as before, and gets one when the buyer is sent to Stripe's page. Behind a page
that draws Stripe's fields there is a PaymentIntent, told from a session by its id: the rest of the shop reads the one
like the other. The same code holds with the vendored copy of bwh_payments_core and with the published package.
"""

import time
from collections.abc import Callable

import frappe
import stripe
from bwh_payments_core.connectors.stripe.base import StripeCheckoutSession
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from frappe.utils import get_url
from frappe.utils.data import cstr

from commera.commera_payment_gateways.paypal.gateway import is_paypal_line_on

CHECKOUT_PATH = "/cart/checkout"
CARD = ["card"]
# How a PaymentIntent reads as a Checkout Session: its state, and whether it is paid. In any other it is still open.
READS_AS = {"succeeded": ("complete", "paid"), "canceled": ("expired", "unpaid")}
# Stripe closes a session of its own page after a day, and never a PaymentIntent.
A_DAY = 24 * 60 * 60
UNFINISHED = ("requires_payment_method", "requires_confirmation", "requires_action")


def is_card_payment(reference: str | None) -> bool:
	"""Whether the payment was opened for the fields of the page, not for Stripe's own page."""
	return cstr(reference).startswith("pi_")


def is_given_up(payment) -> bool:
	"""Refused, or left for a day. The page opens another payment at each try: nobody comes back to this one."""
	refused = payment.status == "requires_payment_method" and payment.last_payment_error
	return bool(refused) or (payment.status in UNFINISHED and payment.created < time.time() - A_DAY)


class EmbeddedStripeClient:
	"""A Stripe client that also opens payments for the fields the checkout page draws.

	`list_ways(amount, currency)` says what those fields take; `on_refused_way(why)` is told when Stripe refuses one."""

	def __init__(self, inner, list_ways: Callable | None = None, on_refused_way: Callable | None = None):
		self.inner = inner
		self.list_ways = list_ways or (lambda amount, currency: CARD)
		self.on_refused_way = on_refused_way or (lambda why: None)

	def __getattr__(self, name):
		return getattr(self.inner, name)

	def create_checkout_session(self, params: dict):
		if label := frappe.flags.commera_payment_label:  # an invoice, not an order (invoice_payments.py)
			params["line_items"][0]["price_data"]["product_data"]["name"] = label
		if frappe.flags.commera_draws_payment_form:
			return self.open_card_payment(params)
		# PayPal has a line of its own, with its fee and its shops: Stripe's page does not offer it beside it.
		if not is_paypal_line_on():
			return self.inner.create_checkout_session(params)
		try:
			return self.inner.create_checkout_session({**params, "excluded_payment_method_types": ["paypal"]})
		except stripe.InvalidRequestError as error:
			if "excluded_payment_method_types" not in f"{error.param} {error}":
				raise
			# An API version that does not know the word still sells; the log says PayPal stayed on the page.
			frappe.log_error(title="Stripe could not leave PayPal out of its page", message=str(error))
			return self.inner.create_checkout_session(params)

	def open_card_payment(self, params: dict) -> StripeCheckoutSession:
		"""Stripe learns the amount and our own reference, nothing of what is bought nor of who buys it."""
		price = params["line_items"][0]["price_data"]
		ways = self.list_ways(price["unit_amount"], price["currency"])
		asked = {
			"amount": price["unit_amount"],
			"currency": price["currency"],
			"description": price["product_data"]["name"],
			"metadata": {"commera_reference": cstr(params.get("client_reference_id"))},
		}
		payments = self.inner.client.payment_intents
		try:
			payment = payments.create({**asked, "payment_method_types": ways})
		except stripe.InvalidRequestError as error:
			if ways == CARD:
				raise
			payment = payments.create({**asked, "payment_method_types": CARD})
			self.on_refused_way(str(error))  # the same payment is taken without it
		# Where the buyer pays: the fields are drawn there. An invoice is not paid on the checkout.
		page = params["cancel_url"] if frappe.flags.commera_payment_label else get_url(CHECKOUT_PATH)
		opened = {"url": page, "success_url": params["success_url"], "cancel_url": params["cancel_url"]}
		return read_as_session(payment).model_copy(update=opened)

	def retrieve_card_payment(self, reference: str):
		return self.inner.client.payment_intents.retrieve(reference)

	def retrieve_checkout_session(self, session_id: str) -> StripeCheckoutSession:
		if not is_card_payment(session_id):
			return self.inner.retrieve_checkout_session(session_id)
		payment = self.retrieve_card_payment(session_id)
		if is_given_up(payment):
			try:
				return self.expire_checkout_session(session_id)
			except stripe.InvalidRequestError:
				payment = self.retrieve_card_payment(session_id)  # paid in between
		return read_as_session(payment)

	def expire_checkout_session(self, session_id: str) -> StripeCheckoutSession:
		"""Stripe refuses it for a payment that went through, or is on its way: the shop then reads it again."""
		if is_card_payment(session_id):
			return read_as_session(self.inner.client.payment_intents.cancel(session_id))
		return self.inner.expire_checkout_session(session_id)

	def list_refunds(self, payment_intent: str) -> list | None:
		if not isinstance(self.inner, LiveStripeClient):  # the tests' stand-in keeps no list
			return None
		return self.inner.client.refunds.list({"payment_intent": payment_intent, "limit": 100}).data


def read_as_session(payment) -> StripeCheckoutSession:
	status, payment_status = READS_AS.get(payment.status, ("open", "unpaid"))
	return StripeCheckoutSession(
		id=payment.id,
		status=status,
		payment_status=payment_status,
		payment_intent=payment.id,
		currency=payment.currency,
	)
