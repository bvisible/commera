# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe.model.document import Document


class CommeraOldAddress(Document):
	def validate(self):
		self.source = (self.source or "").strip().strip("/")

	def on_update(self):
		# Frappe keeps the addresses it found missing: a new redirect must be looked at again.
		frappe.cache.delete_value("website_404")
