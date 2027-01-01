# //// Neoffice — added file (no upstream equivalent). The order of the ways to pay, the merchant's own.
import frappe

from commera.api.admin.payments import get_payment_integration
from commera.commera_b2b.method_display import write_order
from commera.platform.roles import COMMERA_ADMIN


@frappe.whitelist(methods=["POST"])
def save_payment_order(slugs: list | str) -> list[str]:
	"""The methods in the order given, first to last, at the checkout and in the merchant's own list."""
	frappe.only_for(("System Manager", COMMERA_ADMIN))
	slugs = list(dict.fromkeys(frappe.parse_json(slugs)))
	write_order([get_payment_integration(slug)["settings_doctype"] for slug in slugs])
	return slugs
