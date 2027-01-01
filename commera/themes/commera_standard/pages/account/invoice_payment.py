# //// Neoffice — added file (no upstream equivalent): the page that pays an invoice of the account.
import frappe
from frappe import _
from frappe.utils.data import cstr

from commera.commera_swiss_payments import actions
from commera.discovery import seo
from commera.invoice_payments import describe_invoice

no_cache = True


def get_context(context):
	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Pay the invoice"))
	context.invoice = None
	try:
		context.invoice = describe_invoice(cstr(frappe.form_dict.get("id")).strip())
	except frappe.DoesNotExistError:
		# Another customer's reads as one that does not exist.
		frappe.clear_last_message()
		return context
	reference_id = cstr(frappe.form_dict.get("reference_id")).strip() or None
	is_held = context.invoice["is_unbooked"] or context.invoice["is_credited"]
	is_open = context.invoice["is_payable"] and not is_held
	context.asks_for_payment = is_open and not reference_id
	context.provider_buttons = actions.get_provider_buttons() if is_open else {}
	context.payment_config = {
		"invoice": context.invoice,
		"reference_id": reference_id,
		"provider_buttons": context.provider_buttons,
		"provider_fields": actions.get_provider_fields() if is_open else {},
	}
	return context
