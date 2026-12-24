# //// Neoffice — added file (no upstream equivalent). A product feed at a secret address (reseller_catalogues/feeds.py).
from frappe.model.document import Document

from commera.commera_b2b.reseller_catalogues import store


class CommeraResellerFeed(Document):
	def on_trash(self):
		store.remove("feed", self.name)
