# //// Neoffice — added file (no upstream equivalent). Stripe's form drawn inside the checkout page.
"""The card is typed on the shop's checkout, as the old shop did, instead of on Stripe's page.

The connector asks for a Checkout Session as before; only what the client sends changes, so the same code holds
with the vendored copy of bwh_payments_core and with the published package.
"""

import frappe
import stripe
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from frappe.utils import get_url

from commera.commera_payment_gateways.paypal.gateway import is_paypal_line_on

CHECKOUT_PATH = "/cart/checkout"
# The form's name and Stripe.js method differ from one API version to the next, and the installed `stripe`
# picks its own: this one call and its form keep the version they were written for.
API_VERSION = "2025-02-24.acacia"


class EmbeddedStripeClient:
	"""A Stripe client asking for a form the checkout page draws."""

	def __init__(self, inner):
		self.inner = inner

	def __getattr__(self, name):
		return getattr(self.inner, name)

	def create_checkout_session(self, params: dict):
		if label := frappe.flags.commera_payment_label:  # an invoice, not an order (invoice_payments.py)
			params["line_items"][0]["price_data"]["product_data"]["name"] = label
		# PayPal has a line of its own, with its fee and its shops: Stripe's form does not offer it beside it.
		if not is_paypal_line_on():
			return self.create(params)
		try:
			return self.create({**params, "excluded_payment_method_types": ["paypal"]})
		except stripe.InvalidRequestError as error:
			if "excluded_payment_method_types" not in f"{error.param} {error}":
				raise
			# An API version that does not know the word still sells; the log says PayPal stayed on the form.
			frappe.log_error(title="Stripe could not leave PayPal out of its form", message=str(error))
			return self.create(params)

	def create(self, params: dict):
		if not frappe.flags.commera_draws_payment_form:  # that caller sends its buyer to Stripe's page
			return self.inner.create_checkout_session(params)
		asked = {**params, "ui_mode": "embedded", "return_url": params["success_url"]}
		if isinstance(self.inner, LiveStripeClient):
			# Stripe refuses the addresses of its own page beside an embedded form.
			del asked["success_url"], asked["cancel_url"]
			created = self.inner.client.checkout.sessions.create(
				asked, options={"stripe_version": API_VERSION}
			)
			session = self.inner.retrieve_checkout_session(created.id)
		else:
			session = self.inner.create_checkout_session(asked)
		# Where the buyer pays: the form is drawn there. An invoice is not paid on the checkout.
		session.url = params["cancel_url"] if frappe.flags.commera_payment_label else get_url(CHECKOUT_PATH)
		return session

	def get_client_secret(self, session_id: str) -> str | None:
		sessions = self.inner.client.checkout.sessions
		return sessions.retrieve(session_id, options={"stripe_version": API_VERSION}).client_secret

	def list_refunds(self, payment_intent: str) -> list | None:
		if not isinstance(self.inner, LiveStripeClient):  # the tests' stand-in keeps no list
			return None
		return self.inner.client.refunds.list({"payment_intent": payment_intent, "limit": 100}).data
