# //// Neoffice — added file (no upstream equivalent). The loyalty points of the shop.
# The balances are ERPNext's (Loyalty Point Entry); this only says whether the shop shows and takes them.
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.data import flt

from commera.storefront_cache import bump_shop


class CommeraLoyaltySettings(Document):
	def validate(self):
		if not (self.enabled and self.loyalty_program):
			return
		program = frappe.get_cached_doc("Loyalty Program", self.loyalty_program)
		if not program.expense_account or not flt(program.conversion_factor):
			frappe.throw(_("Give the program an expense account and a conversion factor to offer points."))

	def on_update(self):
		bump_shop()  # every price says the points it earns
