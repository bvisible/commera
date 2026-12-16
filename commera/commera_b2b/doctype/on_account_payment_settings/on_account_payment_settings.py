# //// Neoffice — added file (no upstream equivalent). Paying without a gateway, and terms of sale.
from frappe.model.document import Document

from commera.commera_b2b.offline import OnAccount


class OnAccountPaymentSettings(Document, OnAccount):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		enabled: DF.Check
		only_customer_group: DF.Link | None
		payment_terms_template: DF.Link | None
	# end: auto-generated types
