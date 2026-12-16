# //// Neoffice — added file (no upstream equivalent). The Payrexx driver returns every buyer to /payrexx/success,
# //// which finishes only the old shop's requests: a payment opened by Commera goes to its order confirmation.
import frappe
from frappe.website.page_renderers.base_renderer import BaseRenderer

from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE, confirmation_url, has_payments

RETURN_PATH = "payrexx/success"


class ReturnPageRenderer(BaseRenderer):
	def can_render(self):
		if (self.path or "").strip("/") != RETURN_PATH or not has_payments():
			return False
		intent = frappe.form_dict.get("payment_intent")
		return bool(intent) and (
			frappe.db.get_value("Payment Intent", intent, "reference_doctype") == REQUEST_DOCTYPE
		)

	def render(self):
		frappe.flags.redirect_location = confirmation_url(frappe.form_dict.get("payment_intent"))
		raise frappe.Redirect(302)
