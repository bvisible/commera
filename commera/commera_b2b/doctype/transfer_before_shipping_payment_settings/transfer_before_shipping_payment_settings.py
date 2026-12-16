# //// Neoffice — added file (no upstream equivalent). Paying without a gateway, and terms of sale.
import frappe
from frappe import _
from frappe.model.document import Document

from commera.commera_b2b import offline
from commera.commera_b2b.offline import TransferBeforeShipping


class TransferBeforeShippingPaymentSettings(Document, TransferBeforeShipping):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		enabled: DF.Check
		only_customer_group: DF.Link | None
		payment_terms_template: DF.Link | None
		instructions: DF.SmallText | None
		mode_of_payment: DF.Link | None
	# end: auto-generated types

	def validate(self):
		if not self.enabled or self.mode_of_payment:
			return
		modes = offline.get_qr_modes()
		if len(modes) == 1:
			self.mode_of_payment = modes[0]
		elif modes:
			frappe.throw(
				_(
					"Choose the mode of payment whose account the order's QR bill asks to be paid: {0}."
				).format(", ".join(modes))
			)
