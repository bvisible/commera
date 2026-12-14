# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe import _
from frappe.model.document import Document

from commera import old_addresses


class CommeraOldAddress(Document):
	def validate(self):
		self.source = old_addresses.clean_source(self.source)
		self.target = old_addresses.clean_target(self.target)
		old_addresses.check_no_loop(self.source, self.target)
		if frappe.db.exists(self.doctype, {"source": self.source, "name": ["!=", self.name]}):
			frappe.throw(_("{0} already leads somewhere: change that line instead.").format(self.source))

	def on_update(self):
		# Frappe keeps the addresses it found missing: a new redirect must be looked at again.
		frappe.cache.delete_value("website_404")
