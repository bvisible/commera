# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

from bwh_payments_core.connectors.stripe.gateway import StripeGateway
from bwh_payments_core.currency import from_minor_units  # //// Neoffice — see list_refunds
from bwh_payments_core.models import RefundResult  # //// Neoffice — see list_refunds
from frappe.model.document import Document

# //// Neoffice — the card is typed on the checkout page.
from commera.commera_payment_gateways.stripe_embedded import EmbeddedStripeClient


class StripeGatewaySettings(Document, StripeGateway):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		enabled: DF.Check
		failure_url: DF.Data | None
		mode: DF.Literal["Test", "Live"]
		private_key: DF.Password
		public_key: DF.Data
		success_url: DF.Data | None
		webhook_secret: DF.Password | None
	# end: auto-generated types

	# //// Neoffice — Stripe's form inside the checkout (stripe_embedded.py).
	def get_client(self):
		return EmbeddedStripeClient(super().get_client())

	def get_embedded_form(self, session_id: str) -> dict | None:
		secret = self.get_client().get_client_secret(session_id)
		return secret and {"provider": "stripe", "publishable_key": self.public_key, "client_secret": secret}

	# //// Neoffice — upstream's connector cannot list them: a refund whose answer was lost is found again here.
	def list_refunds(self, session_id: str) -> list[RefundResult] | None:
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
