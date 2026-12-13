# //// Neoffice — added file (no upstream equivalent)
from frappe.model.document import Document


class CommeraNewsletterConfirmation(Document):
	"""An address waiting for the link of its confirmation mail. The name is the hash of the code in that
	link, so a copy of this table holds no code that still works. Written by `commera.sdk.shop` only."""
