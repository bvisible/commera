# //// Neoffice — added file (no upstream equivalent). The keys of the PayPal line (paypal/gateway.py).

from frappe.model.document import Document

from commera.commera_payment_gateways.paypal.gateway import PayPalGateway


class PayPalGatewaySettings(Document, PayPalGateway):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		client_id: DF.Data
		client_secret: DF.Password
		enabled: DF.Check
		failure_url: DF.Data | None
		mode: DF.Literal["Test", "Live"]
		success_url: DF.Data | None
		webhook_id: DF.Data | None
	# end: auto-generated types

	def validate(self):
		self.forget_webhook_of_other_keys()
