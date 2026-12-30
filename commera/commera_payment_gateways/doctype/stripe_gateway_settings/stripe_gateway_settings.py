# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

from bwh_payments_core.connectors.stripe.gateway import StripeGateway
from frappe.model.document import Document

from commera.commera_payment_gateways.neoffice_stripe import PaidInNeoffice  # //// Neoffice


# //// Neoffice — on the account connected in Neoffice, by a form drawn in the checkout, with refunds that can be listed.
class StripeGatewaySettings(PaidInNeoffice, Document, StripeGateway):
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

	# //// Neoffice — the card form, the keys and list_refunds moved to PaidInNeoffice (neoffice_stripe.py); upstream defined them here.
	pass
