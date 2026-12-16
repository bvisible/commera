# //// Neoffice — added file (no upstream equivalent). The page where a TWINT payment shows its QR code.
import frappe
from frappe import _
from frappe.utils import fmt_money

from commera import seo
from commera.commera_swiss_payments.twint_page import get_page_data

no_cache = True


def get_context(context):
	try:
		payment = get_page_data(frappe.form_dict.get("reference_id"))
	except frappe.PermissionError:
		# Somebody else's payment is not told apart from one that does not exist.
		raise frappe.DoesNotExistError from None

	from payments.integrations.twint.api import get_ios_schemes

	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Pay with TWINT"))
	context.payment = payment
	context.amount_label = fmt_money(payment["amount"], currency=payment["currency"])
	context.twint_page_config = {
		"status": payment["status"],
		"intent": payment["intent_name"],
		"token": payment["access_token"],
		"code": payment["pairing_token"],
		"confirmationUrl": payment["confirmation_url"],
		"apps": get_ios_schemes()["schemes"],
	}
	return context
