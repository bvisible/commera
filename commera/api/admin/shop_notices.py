# //// Neoffice — added file (no upstream equivalent): where the shop reads its own notices.

import frappe
from frappe.utils import cstr

from commera.api.admin.settings import SETTINGS_DOCTYPE, write_settings_fields
from commera.b2b import visitor_request
from commera.shop_notices import NOTICES_FIELD, clean_addresses


@frappe.whitelist()
def get_shop_notices() -> dict:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="read", throw=True)
	# The database, not the cached settings: the page shows what was just saved.
	settings = frappe.get_doc(SETTINGS_DOCTYPE)
	return {
		"addresses": cstr(settings.get(NOTICES_FIELD)),
		"contact_address": visitor_request.read_contact_address(),
	}


@frappe.whitelist(methods=["POST"])
def save_shop_notices(addresses: str) -> dict:
	write_settings_fields((NOTICES_FIELD,), {NOTICES_FIELD: clean_addresses(addresses)})
	return get_shop_notices()
