# //// Neoffice — added file (no upstream equivalent). Stripe's form drawn inside the checkout page.
"""The card is typed on the shop's checkout, as the old shop did, instead of on Stripe's page.

The connector asks for a Checkout Session as before; only what the client sends changes, so the same code holds
with the vendored copy of bwh_payments_core and with the published package.
"""

import frappe
from bwh_payments_core.connectors.stripe.live import LiveStripeClient
from frappe.utils import get_url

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
		session.url = get_url(CHECKOUT_PATH)  # where the buyer pays: the form is drawn there
		return session

	def get_client_secret(self, session_id: str) -> str | None:
		sessions = self.inner.client.checkout.sessions
		return sessions.retrieve(session_id, options={"stripe_version": API_VERSION}).client_secret
