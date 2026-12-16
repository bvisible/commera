# //// Neoffice — added file (no upstream equivalent). The settings Single of one Swiss gateway.
from frappe.model.document import Document

from commera.commera_swiss_payments.gateway import PayrexxGateway


class PayrexxGatewaySettings(Document, PayrexxGateway):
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
