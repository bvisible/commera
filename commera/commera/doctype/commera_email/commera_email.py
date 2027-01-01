# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

from frappe.model.document import Document


class CommeraEmail(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		email: DF.Literal[
			"order_confirmation",
			"order_cancelled",
			"back_in_stock",
			"order_link",
			"sign_in_code",
			"newsletter_confirmation",  # //// Neoffice — the double opt-in mail of the newsletter
			"order_shipped",
			"order_delivered",
			"order_refunded",
			"order_returned",
			"return_accepted",  # //// Neoffice — the store's answer to a return request
			"return_refused",  # //// Neoffice
			"payment_failed",
			"gift_card",  # //// Neoffice — the gift card bought (commera_loyalty/emails.py)
			"gift_card_balance",  # //// Neoffice — what is left on the card that paid
			"quote_requested",  # //// Neoffice — the copy of a quote request (b2b/quote_emails.py)
			"order_ready_for_pickup",  # //// Neoffice — an order waits at its pickup place (orders/neo_pickup.py)
		]
		email_template: DF.Link | None
		enabled: DF.Check
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		template: DF.Data | None
	# end: auto-generated types

	pass
