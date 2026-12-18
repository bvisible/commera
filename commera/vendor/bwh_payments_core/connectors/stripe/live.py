# //// Neoffice — vendored copy of bwh-payments-core 0.2.1 (MIT); see VENDORED.md. To remove when the fleet runs Python 3.14.
import stripe

from bwh_payments_core.connectors.stripe.base import BaseStripeClient, StripeCheckoutSession, StripeRefund


class LiveStripeClient(BaseStripeClient):
	def __init__(self, api_key: str):
		# Per instance, never the module-level `stripe.api_key`, so two accounts cannot clobber each other.
		client = stripe.StripeClient(api_key)
		# //// Neoffice — stripe 11.6 (osiris) has no `v1` namespace: its services sit on the client itself.
		self.client = getattr(client, "v1", client)

	def create_checkout_session(self, params: dict) -> StripeCheckoutSession:
		return parse_session(self.client.checkout.sessions.create(params))

	def retrieve_checkout_session(self, session_id: str) -> StripeCheckoutSession:
		return parse_session(self.client.checkout.sessions.retrieve(session_id))

	def expire_checkout_session(self, session_id: str) -> StripeCheckoutSession:
		return parse_session(self.client.checkout.sessions.expire(session_id))

	def create_refund(self, params: dict) -> StripeRefund:
		return StripeRefund.model_validate(self.client.refunds.create(params), from_attributes=True)

	def retrieve_refund(self, refund_id: str) -> StripeRefund:
		return StripeRefund.model_validate(self.client.refunds.retrieve(refund_id), from_attributes=True)


def parse_session(session) -> StripeCheckoutSession:
	# StripeObject is attribute-based, not a dict, since SDK 15.
	return StripeCheckoutSession.model_validate(session, from_attributes=True)
