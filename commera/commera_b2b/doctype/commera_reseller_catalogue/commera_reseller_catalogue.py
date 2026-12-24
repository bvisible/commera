# //// Neoffice — added file (no upstream equivalent). A catalogue a reseller made (reseller_catalogues/making.py).
from frappe.model.document import Document

from commera.commera_b2b.reseller_catalogues import store


class CommeraResellerCatalogue(Document):
	def on_trash(self):
		store.remove("book", self.name)
