# //// Neoffice — added file (no upstream equivalent). The settings Single of one Swiss gateway.
import frappe
from frappe import _
from frappe.model.document import Document

from commera.commera_swiss_payments.gateway import TwintGateway
from commera.commera_swiss_payments.twint_account import lay_shop_channel


class TwintGatewaySettings(Document, TwintGateway):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		enabled: DF.Check
	# end: auto-generated types

	def validate(self):
		if self.enabled:
			self.validate_ready()
			if not self.has_account():
				frappe.throw(
					_(
						"The shop has no TWINT account that is surely its own. In the Payments app, keep one provider on and link the shop's account to it, with its company."
					)
				)

	def on_update(self):
		if self.enabled:
			lay_shop_channel(self)
