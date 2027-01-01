# //// Neoffice — added file (no upstream equivalent)

from frappe.model.document import Document


class CommeraConditionPoint(Document):
	"""A line on the state of a used unit: what was checked, or a defect with its photo (part second_hand)."""

	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		image: DF.AttachImage | None
		kind: DF.Literal["Defect", "Check Done"]
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		text: DF.Data
	# end: auto-generated types
	pass
