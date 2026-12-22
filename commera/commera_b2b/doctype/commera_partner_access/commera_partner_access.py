# //// Neoffice — added file (no upstream equivalent). A customer's access to the partner API (partner_api/access.py).
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cint

REQUESTED, ACTIVE, SUSPENDED, REFUSED = "Requested", "Active", "Suspended", "Refused"
MAX_CALLS_PER_MINUTE = 600
MAX_CALLS_PER_DAY = 1000000


class CommeraPartnerAccess(Document):
	def validate(self):
		if not 1 <= cint(self.calls_per_minute) <= MAX_CALLS_PER_MINUTE:
			frappe.throw(_("Calls per minute: between 1 and {0}.").format(MAX_CALLS_PER_MINUTE))
		if not 1 <= cint(self.calls_per_day) <= MAX_CALLS_PER_DAY:
			frappe.throw(_("Calls per day: between 1 and {0}.").format(MAX_CALLS_PER_DAY))
		if self.shop and frappe.db.exists("DocType", "Website Profile"):
			if not frappe.db.exists("Website Profile", self.shop):
				frappe.throw(_("There is no shop named {0}.").format(self.shop))
