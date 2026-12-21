# //// Neoffice — added file (no upstream equivalent). A row of the payment (and delivery) method rules.
from frappe.model.document import Document


class CommeraShopLink(Document):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		website_profile: DF.Link
	# end: auto-generated types
	pass
