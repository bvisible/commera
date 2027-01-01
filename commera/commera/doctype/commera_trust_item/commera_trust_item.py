# //// Neoffice — added file (no upstream equivalent)

from frappe.model.document import Document


class CommeraTrustItem(Document):
	"""A line of the shop's promises on the product page, such as secure payment (part trust_items)."""

	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		icon: DF.Literal[
			"Check",
			"Store",
			"Truck",
			"Lock",
			"Credit Card",
			"Shield",
			"Clock",
			"Gift",
			"Heart",
			"Star",
			"Phone",
			"Award",
		]
		label: DF.Data
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
	# end: auto-generated types
	pass
