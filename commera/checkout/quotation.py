import frappe
from frappe.utils import getdate

from commera import neo_core, shop  # //// Neoffice
from commera.checkout.guest import get_guest_cart_name, is_guest, validate_guest_checkout_enabled
from commera.customers.party import get_party, get_user_email
from commera.orders.naming import TRANSACTION_SERIES  # //// Neoffice
from commera.platform.store_config import get_store_company
from commera.taxes.regional import india


def get_open_cart_quotation_meta(fields: list[str] | None = None, party=None) -> frappe._dict | None:
	"""Canonical open shopping-cart Quotation lookup shared by checkout reads and writes."""
	fields = fields or ["name"]
	if is_guest():
		validate_guest_checkout_enabled()
		cart_name = get_guest_cart_name()
		if not cart_name:
			return None
		if fields == ["name"]:
			return frappe._dict(name=cart_name)
		return frappe.db.get_value("Quotation", cart_name, fields, as_dict=True)

	if party is None:
		party = get_party(create=False)
	if not party:
		return None

	filters = {
		"party_name": party.name,
		"contact_email": get_user_email(),
		"order_type": "Shopping Cart",
		"docstatus": 0,
		# A guest who typed this shopper's email booked that cart to them, but it is not theirs to see.
		"custom_guest_cart_key": ("is", "not set"),
	}
	# //// Neoffice — one open cart per shop (shop.py).
	if stamps := shop.get_cart_stamps():
		rows = frappe.get_all(
			"Quotation", filters=filters, or_filters=stamps, fields=fields, order_by="modified desc", limit=1
		)
		return rows[0] if rows else None
	return frappe.db.get_value("Quotation", filters, fields, order_by="modified desc", as_dict=True)


def get_cart_quotation(party=None):
	if is_guest():
		return get_guest_cart_quotation()

	if not party:
		party = get_party()

	if meta := get_open_cart_quotation_meta(["name"], party=party):
		return frappe.get_cached_doc("Quotation", meta.name)
	return new_cart_quotation(party, get_user_email())


def get_guest_cart_quotation():
	validate_guest_checkout_enabled()
	cart_name = get_guest_cart_name()
	if not cart_name:
		raise frappe.PermissionError
	return frappe.get_cached_doc("Quotation", cart_name)


def new_cart_quotation(party, email: str, contact_person: str | None = None):
	company = get_store_company()
	quotation_doc = frappe.new_doc("Quotation")
	quotation_doc.quotation_to = party.doctype
	quotation_doc.company = company
	quotation_doc.order_type = "Shopping Cart"
	quotation_doc.naming_series = TRANSACTION_SERIES["Quotation"]  # //// Neoffice — no hole in the quotations
	quotation_doc.party_name = party.name
	quotation_doc.contact_person = contact_person or neo_core.get_contact_still_theirs(email)  # //// Neoffice
	quotation_doc.contact_email = email
	quotation_doc.flags.ignore_permissions = True
	with india.gst_template_access():
		quotation_doc.run_method("set_missing_values")
	if india.is_installed():
		india.use_address_without_gstin(quotation_doc)
	if sale_price_list := frappe.get_cached_value("Commera Settings", "Commera Settings", "sale_price_list"):
		quotation_doc.selling_price_list = sale_price_list
	return quotation_doc


def fix_payment_schedule_dates(doc):
	today = getdate()
	for term in doc.get("payment_schedule", []):
		# //// Neoffice — the date can be text (an order mapped from its cart), which upstream compares to a
		# date: with default terms of payment a paid cart never became an order.
		if term.due_date and getdate(term.due_date) < today:
			term.due_date = today
