# //// Neoffice — added file (no upstream equivalent)

from frappe.model.document import Document


class CommeraProductBlock(Document):
	"""Nothing holds one any more: the Website Item has its own videos, tabs and offers. The type goes once every site has
	run move_the_shops_fields_to_the_website_item: an Item whose field still points to it cannot be read without it."""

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
