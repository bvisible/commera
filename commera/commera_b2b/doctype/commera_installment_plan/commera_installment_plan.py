# //// Neoffice — added file (no upstream equivalent). A way to pay an invoice in several parts.
from frappe.model.document import Document


class CommeraInstallmentPlan(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		description: DF.SmallText | None
		fee_percent: DF.Percent
		maximum_amount: DF.Currency
		minimum_amount: DF.Currency
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		payment_terms_template: DF.Link
		title: DF.Data
	# end: auto-generated types
	pass
