# //// Neoffice — added file (no upstream equivalent)

from frappe.model.document import Document


class CommeraProductBlock(Document):
	"""A video, a tab or an offer shown on an item's product page (parts videos, tabs and offers)."""

	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		block_type: DF.Literal["Video", "Tab", "Offer"]
		content: DF.TextEditor | None
		file: DF.Attach | None
		parent: DF.Data
		parentfield: DF.Data
		parenttype: DF.Data
		poster: DF.AttachImage | None
		subtitle: DF.Data | None
		title: DF.Data | None
		url: DF.Data | None
	# end: auto-generated types
	pass
