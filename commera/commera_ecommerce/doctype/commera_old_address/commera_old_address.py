# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe.model.document import Document

from commera import old_addresses


class CommeraOldAddress(Document):
	def validate(self):
		self.source = old_addresses.clean_source(self.source)
		self.target = old_addresses.clean_target(self.target)
		old_addresses.check_no_loop(self.source, self.target)

	def on_update(self):
		# Frappe keeps the addresses it found missing: a new redirect must be looked at again.
		frappe.cache.delete_value("website_404")
