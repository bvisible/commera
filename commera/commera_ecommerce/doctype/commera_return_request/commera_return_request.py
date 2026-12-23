# //// Neoffice — added file (no upstream equivalent)
from frappe.model.document import Document


class CommeraReturnRequest(Document):
	"""What a buyer asks to send back from one parcel; `commera.orders.return_requests` writes every step."""
